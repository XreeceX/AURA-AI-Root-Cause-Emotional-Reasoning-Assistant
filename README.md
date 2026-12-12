# AURA

A personal AI assistant that runs on your own machine. Claude does the planning and writing; a local model handles anything private; your memory and profile stay on your disk.

> Status: Jarvis-style HUD with long-term memory (keyword + meaning search), a local calendar (import/export `.ics`), tasks and reminders, a job tracker, writing-style learning and drafts, a morning brief, a spend cap, a kill switch, encrypted backups, and an approval queue for anything destructive. Private requests are handled, tools included, by a local model. Gmail/Google Calendar and voice come next (they need your accounts and downloads). Design and decisions: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## How privacy works
- **Your data lives outside this repo**, in a data folder (default: `AURA-data` next to the repo, e.g. `X:\AURA-data`; change with `AURA_DATA_DIR`). This repo is public, so nothing personal is ever committed.
- **Privacy router**: a request that mentions one of your never-send topics (health, bank, passwords…) or contains a secret-looking value (card number, password) goes to the **local model only**. Everything else has emails, phone numbers and ID numbers replaced with placeholders before it goes to Claude.
- **Your profile**: Claude sees it without the `private` and `privacy` sections.
- **Audit log**: `<data folder>/logs/audit.jsonl` records every request, and for Claude calls the exact payload that left the machine.
- **Localhost only**: the server binds to `127.0.0.1` and only accepts browser calls from its own pages.

## Setup
1. Python 3.10+.
2. Claude: put your API key from the Claude Console in `.env` as `ANTHROPIC_API_KEY=` (the file is gitignored). Never put keys anywhere else in this repo.
3. Local brain (for private requests): install [Ollama](https://ollama.com), set `OLLAMA_MODELS` to a folder on a big drive, then `ollama pull qwen3:8b` (or set `AURA_LOCAL_MODEL`).
4. `python run.py init`, then edit the `me.yaml` it prints.

## Use
```bash
python run.py status                        # which brains are ready
python run.py ask "Plan my Saturday"        # privacy-routed answer
python run.py ask --dry-run "..."           # show exactly what would be sent; sends nothing
python run.py ask --local "..."             # force the local model
python run.py style-import <folder>         # learn your writing from .eml / .mbox / .txt files (txt: separate messages with a --- line)
python run.py style-guide                   # write your style guide with the local model
python run.py usage                         # Claude spend today / this month vs caps
python run.py reindex                       # embed memories for meaning-based search (ollama pull nomic-embed-text first)
python run.py backup                        # encrypted backup of your data folder (asks for a passphrase)
python run.py verify-backup <file>          # check a backup and list what is inside
python run.py restore <file> --to <folder>  # restore into a NEW, EMPTY folder, then point AURA_DATA_DIR at it
python run.py                               # start the dashboard at http://127.0.0.1:8000
```

**Proactive:** while the server runs, AURA builds a morning brief at 07:30 (`AURA_BRIEF_TIME`) and reminds you about tasks and events 15 minutes ahead. The brief is written locally and never calls Claude. Use "brief me" in the Briefing panel any time.

**Calendar:** export your Google/Outlook calendar as `.ics` and use "import .ics" in the Schedule panel; repeat events are expanded 120 days ahead. Importing twice is safe.

**Privacy of tool results:** anything AURA reads (events, tasks, jobs, memories) is screened before Claude sees it. If an item mentions one of your never-send topics, all of its text is withheld from Claude; emails and phone numbers are masked.

Spend caps default to $3/day and $30/month (`AURA_DAILY_BUDGET_USD`, `AURA_MONTHLY_BUDGET_USD` in `.env`). The KILL SWITCH button in the dashboard (or an empty file named `PAUSED` in your data folder) stops all model calls and actions until you resume.

Writing: AURA drafts emails and messages in your style (`draft_message`), keeps them in the Drafts panel where you can edit them, and never sends without your approval. Sending needs a connected mail account (not built yet).

In the dashboard: chat, memory (add/delete), next-7-days calendar, the approval queue, and a list of what was last sent to Claude. Try: "Remember that I prefer window seats", "Add dentist tomorrow 3pm for an hour", "Delete the dentist event" (this one waits for your approval).

## Evaluations (measure, don't guess)
```bash
cd backend
../.venv/Scripts/python evals/privacy_eval.py          # keyword router on labelled phrases (tuned vs held-out)
../.venv/Scripts/python evals/semantic_eval.py --combined   # the real privacy gate (needs Ollama)
../.venv/Scripts/python evals/tooluse_eval.py          # 16 commands through the local model (needs Ollama)
../.venv/Scripts/python evals/perf_check.py 5000       # speed with a large synthetic dataset
../.venv/Scripts/python -m ruff check app tests evals  # lint (pip install ruff)
```

## Tests
```bash
cd backend
../.venv/Scripts/python -m pytest -q tests     # Windows; use ../.venv/bin/python on Mac/Linux
```

## Layout
```
backend/app/settings.py       settings (env prefix AURA_)
backend/app/core/profile.py   me.yaml loading, cloud view
backend/app/core/privacy.py   routing + redaction
backend/app/core/audit.py     append-only audit log
backend/app/core/llm.py       Claude + local model clients, `ask`
backend/app/cli.py            command line
backend/app/main.py           FastAPI app
backend/app/api.py            HTTP endpoints (/api/...)
backend/app/security.py       host/origin guards
backend/app/models.py, db.py  persistence (SQLite + FTS5)
backend/app/services/         agent, tools + approvals, memory, calendar
frontend/                     dashboard
profile.example.yaml          template for your profile
```
