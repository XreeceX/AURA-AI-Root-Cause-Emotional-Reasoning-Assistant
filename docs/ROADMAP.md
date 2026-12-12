# AURA roadmap

Status: 2026-12-12. 242 tests, lint clean. Everything below marked **built** has been run against the real local models where it uses them.

## Built
- **Core:** settings, profile, audit log (rotating), Claude and local clients, kill switch, spend caps with usage metering
- **Privacy:** keyword router with normalisation and a built-in vocabulary, **plus a local-model semantic check** (93% recall on unseen private phrasings, 0 false positives; strict mode), per-item private flag, tool results screened before Claude sees them
- **Assistant:** chat with tools and an approval queue for anything destructive; the private route can use tools too (16/16 on the tool-use evaluation); live progress; conversations survive a reload
- **Data:** memory (keyword + meaning search), calendar (local, `.ics` import/export), tasks and reminders, job tracker with fit score, writing-style learning and drafts, schema migrations
- **Proactive:** morning brief, task and event reminders, notifications
- **Voice:** push-to-talk, transcribed locally (faster-whisper); spoken replies with on-device voices only
- **Safety and ops:** encrypted backup/restore, background server mode and autostart scripts (not installed), localhost-only API with host/origin guards, lint, evaluations, performance checks
- **Optional, off until configured:** Telegram phone alerts/approvals (token), web lookups for places and jobs (setting)
- **Docs:** `docs/ARCHITECTURE.md` (29 decisions, threat model), `docs/USER_GUIDE.md`

## Waiting on you
| Item | What I need |
|---|---|
| Live Claude test, real cost figures | `ANTHROPIC_API_KEY` in `X:\AURA\.env` |
| Gmail and Google/Outlook calendar sync | Which provider, then OAuth keys |
| Learn your writing style | A folder of your sent mail (`.eml`, `.mbox` or `.txt`) |
| Phone alerts | A Telegram bot token (steps in the user guide) |
| Your details | Edit `X:\AURA-data\profile\me.yaml`; confirm your languages, city and monthly spend cap |
| Autostart | Run `scripts\install-autostart.ps1` yourself if you want it |

## Ideas, not started
- Speaker verification and a wake word (deliberately later: a button press plus the approval queue is the safer first design)
- Non-English privacy checks (the vocabulary and the evaluation sets are English)
- A VeraCrypt volume for the data folder (you install it; I point AURA at it)
- GPU speech recognition (needs CUDA libraries) to cut transcription from about 5 s to under 1 s
- A smaller dedicated model for the privacy check, to cut the 0.5 s per message further
- Inbox triage and mail sending once a provider is connected (sending stays approval-gated)
