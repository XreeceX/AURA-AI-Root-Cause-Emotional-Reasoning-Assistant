# AURA roadmap

Status as of 2026-12-12. Items marked **keyless** need no accounts or keys, so they can be built and tested now. Items marked **blocked** wait on the user.

## Done
- Phase 0: settings, profile, privacy router, audit log, Claude + local clients, CLI
- Phase 1: chat agent, memory (FTS5), local calendar, tools with permission tiers, approval queue, localhost guards, dashboard
- HUD redesign
- Phase 2 (keyless): spend cap, kill switch, writing-style import + guide, drafts

## Completed in the autonomous run (all 8 items below are built, tested and committed on `feature/autonomy-batch`)
Tasks and job tracker; local-model tool use; scheduler + morning brief; `.ics` import/export; encrypted backup/restore; semantic memory; streaming progress; security review (found and fixed: tool results bypassing the privacy router, per-item privacy, hostile recurrence rules).

## This run (keyless, built in this order)
1. **Tasks, reminders, job tracker.** `Task` (title, due, done) and `Job` (company, role, url, status, notes, fit score vs profile). Tools: add/list/complete task, add/list/update job. Both feed the morning brief.
2. **Local model can use tools.** Ollama tool calling for the private route, so a private request ("add my dentist appointment") can act without ever reaching Claude. Same permission tiers and approvals.
3. **Scheduler + notifications + morning brief.** In-process scheduler (no new service). Builds a brief from calendar, tasks, approvals, drafts, jobs and spend; stored as notifications and shown in the HUD. Written by the local model, so it is free and private.
4. **Calendar import/export (.ics).** Bring Google/Outlook calendars in via an exported file; export back out.
5. **Encrypted backup and restore.** Passphrase-derived key (scrypt + AES-GCM via `cryptography`); the 3-2-1 plan's first copy.
6. **Semantic memory.** Local embeddings through Ollama (`nomic-embed-text`) blended with the keyword search; falls back to keywords when the embedding model is not installed.
7. **Streaming replies.** Server-sent events so text appears as it is written.
8. **Security review + docs.** Re-check the new surface (tools, scheduler, backup), update ARCHITECTURE and README.

## Next (blocked or needs a decision)
- **Blocked on your key:** live Claude test, cost calibration.
- **Blocked on Google vs Outlook:** Gmail and Calendar providers behind the existing `MailProvider` and `CalendarProvider` interfaces; inbox triage.
- **Needs your OK to download:** voice (Whisper speech-to-text ~1.5 GB, a local text-to-speech voice, speaker verification), semantic memory model (~270 MB).
- **Needs your OK on privacy:** web lookups (restaurants, events, job boards) send a query to an outside service; planned as an opt-in setting, off by default.
- VeraCrypt vault for the data folder (you install it; I wire the path).
- Phone approvals (Telegram bot) once you have a token.
