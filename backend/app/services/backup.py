"""Encrypted backup and restore of the data folder.

Format of a `.aurabak` file:
    MAGIC (8) | scrypt salt (16) | AES-GCM nonce (12) | ciphertext+tag
The key comes from your passphrase via scrypt (n=2**15, r=8, p=1). Nothing is
stored that could recover the passphrase: lose it and the backup is unreadable,
which is the point (copy the file anywhere, even to a cloud drive).

The payload is a tar.gz of the data folder. The SQLite database is copied with
SQLite's own backup API so the copy is consistent even while AURA is running.

Restore never writes into your live data folder: it extracts into an empty
folder you choose, refuses path tricks in the archive, and checks the database.
"""
import io
import os
import sqlite3
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from ..settings import settings

MAGIC = b"AURABK01"
SALT_LEN, NONCE_LEN = 16, 12
SKIP_TOP_LEVEL = {"PAUSED", "backups"}
MAX_PLAIN_BYTES = 2 * 1024**3  # refuse to build/extract archives larger than 2 GB


class BackupError(RuntimeError):
    pass


def _key(passphrase: str, salt: bytes) -> bytes:
    if len(passphrase) < 8:
        raise BackupError("Passphrase must be at least 8 characters.")
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode("utf-8"))


def _build_archive(data_dir: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar, tempfile.TemporaryDirectory() as tmp:
        for path in sorted(data_dir.rglob("*")):
            rel = path.relative_to(data_dir)
            if not path.is_file() or rel.parts[0] in SKIP_TOP_LEVEL or path.is_symlink():
                continue
            if path.suffix == ".db":
                copy = Path(tmp) / rel.name
                src, dst = sqlite3.connect(path), sqlite3.connect(copy)
                try:
                    src.backup(dst)  # consistent copy even while AURA is writing
                finally:
                    src.close()
                    dst.close()
                tar.add(copy, arcname=rel.as_posix())
            else:
                tar.add(path, arcname=rel.as_posix())
    data = buf.getvalue()
    if len(data) > MAX_PLAIN_BYTES:
        raise BackupError("Data folder is too large to back up in one file.")
    return data


def create(passphrase: str, out_dir: Optional[Path] = None, data_dir: Optional[Path] = None) -> Path:
    data_dir = Path(data_dir or settings.data_dir)
    if not data_dir.exists():
        raise BackupError(f"Data folder not found: {data_dir}")
    out_dir = Path(out_dir or settings.backup_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    salt, nonce = os.urandom(SALT_LEN), os.urandom(NONCE_LEN)
    ciphertext = AESGCM(_key(passphrase, salt)).encrypt(nonce, _build_archive(data_dir), MAGIC)
    out = out_dir / f"aura-{datetime.now():%Y%m%d-%H%M%S}.aurabak"
    out.write_bytes(MAGIC + salt + nonce + ciphertext)
    return out


def _decrypt(file: Path, passphrase: str) -> bytes:
    raw = Path(file).read_bytes()
    if len(raw) < len(MAGIC) + SALT_LEN + NONCE_LEN + 16 or raw[: len(MAGIC)] != MAGIC:
        raise BackupError("Not an AURA backup file (or it is damaged).")
    salt = raw[len(MAGIC): len(MAGIC) + SALT_LEN]
    nonce = raw[len(MAGIC) + SALT_LEN: len(MAGIC) + SALT_LEN + NONCE_LEN]
    body = raw[len(MAGIC) + SALT_LEN + NONCE_LEN:]
    try:
        return AESGCM(_key(passphrase, salt)).decrypt(nonce, body, MAGIC)
    except InvalidTag:
        raise BackupError("Wrong passphrase, or the backup file is damaged.") from None


def _safe_members(tar: tarfile.TarFile, target: Path) -> List[tarfile.TarInfo]:
    root = target.resolve()
    members, total = [], 0
    for m in tar.getmembers():
        dest = (root / m.name).resolve()
        if not m.isfile() or root not in dest.parents:  # only plain files, only inside target
            raise BackupError(f"Unsafe entry in backup: {m.name!r}")
        total += m.size
        if total > MAX_PLAIN_BYTES:
            raise BackupError("Backup expands to more than 2 GB; refusing.")
        members.append(m)
    return members


def verify(file: Path, passphrase: str) -> Dict[str, object]:
    """Decrypt and list the contents without extracting anything."""
    plain = _decrypt(file, passphrase)
    with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
        names = [m.name for m in _safe_members(tar, Path("/x"))]
    return {"files": names, "bytes": len(plain)}


def restore(file: Path, passphrase: str, target: Path) -> Dict[str, object]:
    target = Path(target)
    if target.exists() and any(target.iterdir()):
        raise BackupError(f"{target} is not empty. Restore into a new, empty folder.")
    plain = _decrypt(file, passphrase)
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
        members = _safe_members(tar, target)
        for m in members:
            dest = target / m.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(tar.extractfile(m).read())
    checked = []
    for db in target.rglob("*.db"):
        conn = sqlite3.connect(db)
        try:
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            conn.close()
        if not ok:
            raise BackupError(f"Restored database {db.name} failed its integrity check.")
        checked.append(db.name)
    return {"files": [m.name for m in members], "databases_checked": checked}
