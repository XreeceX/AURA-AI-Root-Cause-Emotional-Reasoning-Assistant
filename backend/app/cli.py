"""AURA command line.

    python run.py init                  create the data folder and your profile
    python run.py status                show which brains are ready
    python run.py ask "..."             ask AURA (privacy-routed)
    python run.py ask --dry-run "..."   show exactly what would be sent, send nothing
    python run.py ask --local "..."     force the local model
    python run.py style-import <folder> learn your writing style (.eml, .mbox, .txt)
    python run.py style-guide           write your style guide (local model)
    python run.py usage                 Claude spend vs caps
    python run.py backup                encrypted backup of your data folder
    python run.py verify-backup <file>  check a backup
    python run.py restore <file> --to <new empty folder>
"""
import argparse
import json
import sys
from pathlib import Path

from .core import llm
from .core.profile import ensure_profile
from .settings import settings


def cmd_init(_args):
    path = ensure_profile()
    (settings.data_dir / "logs").mkdir(parents=True, exist_ok=True)
    print(f"Data folder: {settings.data_dir}")
    print(f"Profile:     {path}  <- edit this with your details")


def cmd_status(_args):
    print(json.dumps({"data_dir": str(settings.data_dir), **llm.status()}, indent=2))


def cmd_style_import(args):
    from .db import get_session, init_db
    from .services import style

    init_db()
    with get_session() as db:
        r = style.import_path(db, Path(args.path), args.audience)
        print(f"Imported {r['added']} samples ({r['private']} private, kept local); skipped {r['skipped']}.")
        print(json.dumps(style.counts(db)))


def cmd_style_guide(_args):
    from .db import get_session, init_db
    from .services import style

    init_db()
    try:
        with get_session() as db:
            guide = style.generate_guide(db)
    except (ValueError, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print(f"Saved to {settings.style_guide_path}\n\n{guide}")


def _passphrase(confirm: bool) -> str:
    import getpass

    p = getpass.getpass("Backup passphrase (min 8 chars; there is no recovery if you lose it): ")
    if confirm and getpass.getpass("Repeat passphrase: ") != p:
        raise SystemExit("Passphrases did not match.")
    return p


def cmd_backup(args):
    from .services import backup

    try:
        out = backup.create(_passphrase(confirm=True), Path(args.out) if args.out else None)
    except backup.BackupError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print(f"Encrypted backup written: {out}\nCopy it somewhere else too (another drive, a cloud folder): it is unreadable without your passphrase.")


def cmd_verify_backup(args):
    from .services import backup

    try:
        info = backup.verify(Path(args.file), _passphrase(confirm=False))
    except backup.BackupError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print(f"OK: {len(info['files'])} files, {info['bytes']:,} bytes\n  " + "\n  ".join(info["files"]))


def cmd_restore(args):
    from .services import backup

    try:
        info = backup.restore(Path(args.file), _passphrase(confirm=False), Path(args.to))
    except backup.BackupError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print(f"Restored {len(info['files'])} files to {args.to} (databases checked: {', '.join(info['databases_checked']) or 'none'}).\n"
          "To use it, point AURA_DATA_DIR at that folder.")


def cmd_reindex(_args):
    from .db import get_session, init_db
    from .services import embeddings

    init_db()
    embeddings.reset_cooldown()
    done = total = 0
    with get_session() as db:
        while True:
            n = embeddings.backfill(db, limit=100)
            if not n:
                break
            done += n
        if not embeddings.available():
            print(f"Embedding model `{settings.embed_model}` is not available. Run: ollama pull {settings.embed_model}", file=sys.stderr)
            return 1
    print(f"Embedded {done} memories with {settings.embed_model}.")


def cmd_voice_setup(_args):
    from .services import voice

    print(f"Downloading the `{settings.stt_model}` speech model into {settings.models_dir / 'whisper'} (once; runs locally afterwards)...")
    try:
        voice.setup()
    except voice.VoiceUnavailable as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print("Speech model ready. Use the microphone button in the dashboard.")


def cmd_usage(_args):
    from .db import get_session, init_db
    from .services import usage

    init_db()
    with get_session() as db:
        print(json.dumps(usage.summary(db), indent=2))


def cmd_ask(args):
    text = " ".join(args.text)
    try:
        a = llm.ask(text, dry_run=args.dry_run, force_local=args.local)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print(f"[route: {a.route} -> {a.model}] reasons: {', '.join(a.reasons)}"
          + (f" | redacted: {', '.join(a.redactions)}" if a.redactions else ""))
    if a.dry_run:
        print(json.dumps(a.payload, indent=2, ensure_ascii=False))
    else:
        print(a.text)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="aura")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    si = sub.add_parser("style-import", help="learn your writing style from a folder of .eml/.mbox/.txt files")
    si.add_argument("path")
    si.add_argument("--audience", default="general")
    si.set_defaults(fn=cmd_style_import)
    sub.add_parser("style-guide", help="write your style guide with the local model").set_defaults(fn=cmd_style_guide)
    sub.add_parser("usage", help="show Claude spend vs caps").set_defaults(fn=cmd_usage)
    sub.add_parser("voice-setup", help="download the local speech-to-text model (once)").set_defaults(fn=cmd_voice_setup)
    sub.add_parser("reindex", help="embed memories for semantic search (needs the embedding model)").set_defaults(fn=cmd_reindex)
    b = sub.add_parser("backup", help="encrypted backup of your data folder")
    b.add_argument("--out", help="folder for the backup file (default: AURA-backups next to the data folder)")
    b.set_defaults(fn=cmd_backup)
    vb = sub.add_parser("verify-backup", help="check a backup file and list its contents")
    vb.add_argument("file")
    vb.set_defaults(fn=cmd_verify_backup)
    rs = sub.add_parser("restore", help="restore a backup into a new, empty folder")
    rs.add_argument("file")
    rs.add_argument("--to", required=True)
    rs.set_defaults(fn=cmd_restore)
    a = sub.add_parser("ask")
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--local", action="store_true")
    a.add_argument("text", nargs="+")
    a.set_defaults(fn=cmd_ask)
    args = p.parse_args(argv)
    return args.fn(args) or 0


if __name__ == "__main__":
    sys.exit(main())
