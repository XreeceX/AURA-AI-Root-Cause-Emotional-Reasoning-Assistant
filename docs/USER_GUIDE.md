# AURA user guide

AURA is your personal assistant. It runs on your own computer, keeps your data in a folder only you can reach, and uses Claude for thinking only on requests that are safe to send. Anything private is handled by a model on your own machine.

## First-time checklist

1. **Claude key** (needed for the Claude side). Create an API key in the Claude Console and put it in `X:\AURA\.env` after `ANTHROPIC_API_KEY=`. Nobody else needs it, and the file is not committed to GitHub.
2. **Your profile.** Open `X:\AURA-data\profile\me.yaml` and replace the placeholder name, city, work, food and routine details. Add anything that must never go to Claude to `never_send_topics`.
3. **Start it.** Double-click `AURA.cmd` (or run `python run.py`). The dashboard opens at http://127.0.0.1:8000/. It is reachable from this computer only.
4. **Optional, once:**
   - Spoken input: `python run.py voice-setup` (downloads the speech model, about 460 MB).
   - Meaning-based memory search: `ollama pull nomic-embed-text`, then `python run.py reindex`.
   - Learn your writing style: export some sent mail (`.eml`/`.mbox`) or put messages in a `.txt` file (one message per block, blocks separated by a line of `---`), then `python run.py style-import <folder>` and `python run.py style-guide`.
   - Start with Windows: run `.\scripts\install-autostart.ps1` in PowerShell (undo with `uninstall-autostart.ps1`).
5. **Back up.** `python run.py backup` asks for a passphrase and writes an encrypted file. Copy that file to another drive or a cloud folder. If you lose the passphrase the backup cannot be opened, by design.

## Using it

Type or speak a command in the bar at the bottom. Examples:

- "Remember that I prefer window seats."
- "Add gym tomorrow 6pm for an hour." / "What is on my calendar this week?"
- "Add a task: renew my passport, due Friday."
- "Draft an email to Sam asking about dinner on Saturday." (it writes it in your style and saves a **draft**; nothing is sent)
- "Save this job: Python Developer at Acme, remote."
- "Brief me." (or use the Briefing panel's button)

**Microphone:** click MIC or press `Ctrl+M`, speak, click again. Speech is turned into text on this computer and nothing is recorded to disk.

### What the panels do

| Panel | What it is |
|---|---|
| Briefing | Morning brief (07:30) and reminders (15 min before tasks and events). "Brief me" makes one now. |
| Schedule | Next 7 days. Import a Google/Outlook calendar export (`.ics`) or export yours. |
| Tasks | Your open tasks and reminders. |
| Memory | What AURA remembers. Delete or add entries. |
| Approvals | Anything destructive or outward-facing waits here for your click. |
| Drafts | Emails and messages AURA wrote. Edit, send (needs approval) or discard. |
| Jobs | Saved jobs, best fit first. |
| Transmissions | The last things that were sent to Claude, so you can always check. |

### Safety controls

- **KILL SWITCH** (top right) stops all model calls and actions at once. If the page is not responding, create an empty file called `PAUSED` in `X:\AURA-data` to do the same.
- **Spend cap:** shown at the top. Defaults to $3 a day and $30 a month; change `AURA_DAILY_BUDGET_USD` / `AURA_MONTHLY_BUDGET_USD` in `.env`.
- **PRIV tags:** hover an item and click PRIV to mark it private. Private items are never shown to Claude.
- **LOCAL ONLY** switch next to the send button forces one message to stay on this machine.
- **Web lookups** (restaurants, job boards) are **off**. They send only your search words to OpenStreetMap, Remotive and Arbeitnow. Turn on with `AURA_WEB_LOOKUPS_ENABLED=true` in `.env`; every lookup is logged.

## Phone alerts and approvals (optional, Telegram)

Telegram is a third party and its servers see these messages, so this is off until you set it up, and the messages are kept thin.

1. In Telegram, talk to **@BotFather**, create a bot, and copy its token into `.env` as `TELEGRAM_BOT_TOKEN=`.
2. Restart AURA, open your new bot in Telegram and send `/start`. It replies with your chat id.
3. Put that in `.env` as `TELEGRAM_CHAT_ID=` and restart. AURA now obeys only that chat.

What you get: an alert when something needs approval (with Approve / Reject buttons for low-risk items such as forgetting a memory or deleting an event), reminders, and "your brief is ready". Sending an email always needs the dashboard. Commands: `/status`, `/approvals`, `/pause` (turns the kill switch on; turn it off in the dashboard). Messages never contain private details, and you cannot chat with AURA through Telegram.

## How your privacy is protected (plain version)

- Everything you store is in `X:\AURA-data` on your computer. The code lives in the public GitHub repo; your data never does.
- Before any message goes to Claude, AURA checks it twice. First a fast keyword check (health, money, passwords, passports, legal matters, anything on your own list, card numbers, keys). Then your **local model reads it for meaning**, so "I get dizzy whenever I stand up" is caught even though it contains no keyword. If either check says private, **it never leaves your computer**; the local model answers instead. In testing on phrasings it had never seen, this caught 93% of private messages with no ordinary request wrongly held back.
- This needs Ollama running. If it is not, AURA assumes the worst and will not send anything to Claude until it is back ("strict mode"; relax it with `AURA_PRIVACY_STRICT=false` if you prefer keywords only).
- Emails, phone numbers and ID numbers are replaced with placeholders in what Claude does see.
- What Claude reads back from your calendar, tasks, jobs and memory is checked the same way. An item that is private is hidden whole.
- The audit log (`X:\AURA-data\logs\audit.jsonl`) records exactly what was sent. The Transmissions panel shows the latest.
- This is a safety net built on keywords, so it can miss something phrased in an unusual way. Use PRIV or LOCAL ONLY when you want certainty.

## If something goes wrong

| Symptom | Fix |
|---|---|
| Top bar says CLAUDE NO KEY | Put `ANTHROPIC_API_KEY=` in `.env` and restart. |
| LOCAL OFFLINE | Start Ollama (it runs from the Start menu / system tray). |
| MIC says the speech model is not installed | `python run.py voice-setup`. |
| Replies say a budget was reached | Wait for tomorrow, raise the cap in `.env`, or use LOCAL ONLY. |
| Everything is red and PAUSED | The kill switch is on: click RESUME (or delete the `PAUSED` file). |
| You want a clean restore | `python run.py restore <backup> --to <new empty folder>`, then set `AURA_DATA_DIR` to it. |

## Not built yet

Gmail and Google/Outlook calendar sync (needs your choice of provider and an account connection), wake word and speaker recognition, an encrypted drive for the data folder (VeraCrypt). See `docs/ROADMAP.md`.
