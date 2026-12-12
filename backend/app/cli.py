"""AURA command line.

    python run.py init                  create the data folder and your profile
    python run.py status                show which brains are ready
    python run.py ask "..."             ask AURA (privacy-routed)
    python run.py ask --dry-run "..."   show exactly what would be sent, send nothing
    python run.py ask --local "..."     force the local model
    python run.py style-import <folder> learn your writing style (.eml, .mbox, .txt)
    python run.py style-guide           write your style guide (local model)
    python run.py usage                 Claude spend vs caps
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
    a = sub.add_parser("ask")
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--local", action="store_true")
    a.add_argument("text", nargs="+")
    a.set_defaults(fn=cmd_ask)
    args = p.parse_args(argv)
    return args.fn(args) or 0


if __name__ == "__main__":
    sys.exit(main())
