import io
import sqlite3
import tarfile

import pytest

from app.services import backup, memory as mem
from app.settings import settings

PW = "correct horse battery"


def seed(db):
    mem.remember(db, "Priya likes jazz")
    (settings.data_dir / "style").mkdir(exist_ok=True)
    (settings.data_dir / "style" / "style_guide.md").write_text("- warm and casual\n", encoding="utf-8")
    (settings.data_dir / "PAUSED").write_text("x")
    (settings.data_dir / "backups").mkdir(exist_ok=True)
    (settings.data_dir / "backups" / "old.aurabak").write_bytes(b"junk")


def test_roundtrip_restores_database_and_files(db, tmp_path):
    seed(db)
    out = backup.create(PW, tmp_path / "bk")
    info = backup.verify(out, PW)
    assert "aura.db" in info["files"] and "style/style_guide.md" in info["files"]
    assert "PAUSED" not in info["files"] and not any(f.startswith("backups") for f in info["files"])
    restored = tmp_path / "restored"
    res = backup.restore(out, PW, restored)
    assert res["databases_checked"] == ["aura.db"]
    assert (restored / "style" / "style_guide.md").read_text(encoding="utf-8") == "- warm and casual\n"
    conn = sqlite3.connect(restored / "aura.db")
    try:
        assert conn.execute("SELECT text FROM memory").fetchone()[0] == "Priya likes jazz"
    finally:
        conn.close()


def test_backup_file_is_encrypted(db, tmp_path):
    seed(db)
    raw = backup.create(PW, tmp_path).read_bytes()
    assert raw.startswith(backup.MAGIC)
    assert b"Priya" not in raw and b"SQLite format" not in raw and b"jazz" not in raw


def test_wrong_passphrase_and_tampering_are_rejected(db, tmp_path):
    seed(db)
    out = backup.create(PW, tmp_path)
    with pytest.raises(backup.BackupError, match="Wrong passphrase"):
        backup.verify(out, "not the right one")
    data = bytearray(out.read_bytes())
    data[-5] ^= 0xFF
    out.write_bytes(bytes(data))
    with pytest.raises(backup.BackupError):
        backup.verify(out, PW)


def test_not_a_backup_file(tmp_path):
    f = tmp_path / "x.aurabak"
    f.write_bytes(b"hello world" * 10)
    with pytest.raises(backup.BackupError, match="Not an AURA backup"):
        backup.verify(f, PW)


def test_short_passphrase_refused(db, tmp_path):
    with pytest.raises(backup.BackupError, match="at least 8"):
        backup.create("short", tmp_path)


def test_restore_refuses_non_empty_target(db, tmp_path):
    seed(db)
    out = backup.create(PW, tmp_path)
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "important.txt").write_text("do not overwrite")
    with pytest.raises(backup.BackupError, match="not empty"):
        backup.restore(out, PW, busy)
    assert (busy / "important.txt").read_text() == "do not overwrite"


def _evil_backup(tmp_path, member: tarfile.TarInfo, payload=b"x"):
    """Craft a validly encrypted archive containing a hostile entry."""
    import os
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.addfile(member, io.BytesIO(payload))
    salt, nonce = os.urandom(16), os.urandom(12)
    f = tmp_path / "evil.aurabak"
    f.write_bytes(backup.MAGIC + salt + nonce + AESGCM(backup._key(PW, salt)).encrypt(nonce, buf.getvalue(), backup.MAGIC))
    return f


def test_path_traversal_in_archive_is_blocked(tmp_path):
    m = tarfile.TarInfo("../../escaped.txt")
    m.size = 1
    evil = _evil_backup(tmp_path, m)
    target = tmp_path / "out"
    with pytest.raises(backup.BackupError, match="Unsafe"):
        backup.restore(evil, PW, target)
    assert not (tmp_path / "escaped.txt").exists()


def test_absolute_path_and_symlink_entries_are_blocked(tmp_path):
    absolute = tarfile.TarInfo("/etc/evil")
    absolute.size = 1
    with pytest.raises(backup.BackupError, match="Unsafe"):
        backup.restore(_evil_backup(tmp_path, absolute), PW, tmp_path / "o1")
    link = tarfile.TarInfo("link")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    with pytest.raises(backup.BackupError, match="Unsafe"):
        backup.restore(_evil_backup(tmp_path, link, b""), PW, tmp_path / "o2")


def test_missing_data_folder(tmp_path):
    with pytest.raises(backup.BackupError, match="not found"):
        backup.create(PW, tmp_path, data_dir=tmp_path / "nope")
