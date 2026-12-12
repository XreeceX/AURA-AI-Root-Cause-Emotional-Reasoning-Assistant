# AURA architecture

Personal assistant for one user, running on their own machine. This document records the structure, the decisions, and the threat model. Update it when a decision changes.

## 1. Goals and non-goals
**Goals:** one person's assistant; their data stays on their disk; Claude for reasoning with the least context possible; every outward action visible and approvable; each integration replaceable.
**Non-goals (for now):** multi-user, cloud hosting, autonomous money movement, acting without an audit trail.

## 2. Layers (dependencies point downward only)

```
 frontend/            dashboard (static, same origin)
 api.py               HTTP: validate input, call services, shape output
 security.py          host + origin guards (localhost-only API)
 services/agent.py    chat orchestrator: privacy route -> tool loop
 services/tools.py    tool registry, permission tiers, approval queue
 services/memory.py   long-term memory (SQLite FTS5)
 services/calendar.py CalendarProvider interface + LocalCalendar
 core/privacy.py      route (local vs Claude) + redaction
 core/llm.py          Claude and Ollama clients
 core/audit.py        append-only JSONL log
 core/profile.py      me.yaml + cloud view
 models.py / db.py    persistence
```
Rules: services never import `api`; `core` never imports `services`; the LLM call is injected into the agent so the loop is testable offline.

## 3. Data placement
| Data | Location | Leaves the machine? |
|---|---|---|
| Code, templates | `X:\AURA` (public GitHub) | yes (public) |
| Profile, DB, memory, audit log | `X:\AURA-data` (`AURA_DATA_DIR`) | no |
| Local model weights | `X:\AURA-models` | no |
| Secrets | `X:\AURA\.env` (gitignored) | no |
| Per-request context | Claude API | yes, redacted and minimal, logged first |

## 4. Decision records

**ADR-1 Build on the AURA repo, strip the old app.** Keeps history and remote; old emotion classifiers removed (heavy, unrelated).

**ADR-2 Personal data outside the repo.** The remote is public. Data lives in `AURA_DATA_DIR`; `.gitignore` is a second layer, not the first.

**ADR-3 Privacy router before every model call.** Never-send topics and secret-looking values route to the local model; everything else is redacted (email, phone, ID numbers) before it goes to Claude. Even the list of sensitive topics is withheld from Claude. Limitation: keyword rules are a floor, not a guarantee, so the audit log shows what was sent.

**ADR-4 Permission tiers in one choke point.** `tools.execute` is the only way the agent changes state. Tier 0 read, tier 1 reversible and private (auto, logged), tier 2 outward or destructive (approval queue; the model is told it is pending and must not retry). Approvals execute server-side with the stored arguments, never re-asking the model.

**ADR-5 Tool results are data, not instructions.** Stated to the model, and structurally enforced: the only state-changing paths are tier-gated, so an injected instruction in a remembered note or (later) an email can at worst queue an approval you must click.

**ADR-6 Redacted history only.** Messages store both the real text (local) and the redacted text. Only redacted turns from Claude-routed messages are ever replayed to Claude; private turns never are.

**ADR-7 Memory is SQLite FTS5 first.** Zero extra dependencies, exact-match recall. Semantic search (local embeddings) is added when keyword recall is not enough; the `memory.search` interface does not change.

**ADR-8 Calendar behind `CalendarProvider`.** Phase 1 uses a local calendar so the whole loop works without keys. Google or Outlook providers implement the same interface.

**ADR-9 Localhost-only API with host and origin checks.** Binding to 127.0.0.1 stops the network; Host-header validation stops DNS rebinding; Origin validation on state-changing requests stops cross-site requests from other tabs. The dashboard is served from the same origin and writes DOM text with `textContent` only.

**ADR-10 Claude through the SDK, fallbacks on, effort `medium`.** Opus 5.5 main model; server-side fallback on safety declines; system prompt + profile marked cacheable. Auth via `ANTHROPIC_API_KEY` in `.env` (the `ant` CLI is not installed on this machine).

**ADR-11 Spend is metered and capped before every Claude call.** Each response's token usage is priced and stored; `usage.check_budget` runs before each model call in the tool loop and refuses when the daily or monthly cap is reached (defaults $3 / $30, `AURA_DAILY_BUDGET_USD` / `AURA_MONTHLY_BUDGET_USD`). Local-model requests are free and never blocked. Prices are a dated snapshot in `services/usage.py`; unknown models are priced as Opus so the guard errs safe.

**ADR-12 Kill switch is a flag file.** `X:\AURA-data\PAUSED` stops all model calls and every non-read tool and approval. A file survives restarts and can be created by hand if the server hangs; the dashboard button just toggles it. Rejecting an approval is always allowed.

**ADR-13 Writing style by retrieval, not training.** Samples of your own writing (`.eml`, `.mbox`, `.txt`) are stored with a full-text index. The style guide is generated by the local model, so raw samples are never sent to a cloud model to build it. Claude sees the guide plus up to five similar samples, only if they are not `private`, redacted and truncated. Your edits to drafts are kept next to AURA's original (`original_body`) as the feedback signal for the next guide.

**ADR-14 Drafts are first-class, sending is separate and gated.** `draft_message` (tier 1) only saves. `send_draft` is tier 2 and goes through the approval queue, then through a `MailProvider`. No provider is connected yet, so an approved send fails with a clear message and the draft is kept. Connecting Gmail or Outlook cannot make AURA send on its own.

**ADR-15 Tool results are screened per item before Claude sees them.** Calendar events, tasks, jobs and drafts carry no private flag, so `tools.sanitize_for_cloud` runs the privacy router over each returned item's free-text fields (`TEXT_KEYS`): if any field trips the router the whole item's text is withheld (a "health check" title also hides its notes), otherwise emails, phones and ids are masked. Dates, ids and numbers are left alone. The local route sees everything. A regression test seeds one private item of every kind and asserts no read tool leaks it.

**ADR-16 The private route can act.** The local model (Ollama tool calling) uses the same registry, tiers and approval queue as Claude, with private memory visible because nothing leaves the machine. Verified against `qwen3:8b`. A smaller model is easier to mislead, which is why the tier gate lives in `tools.execute`, not in the prompt.

**ADR-17 Proactive work is an in-process tick with dedupe keys.** `scheduler.tick` is a plain function (tested directly) called by a daemon thread every 30 s: daily brief, task and event reminders, embedding backfill. Every notification has a dedupe key so restarts and double ticks never repeat it; the kill switch stops all of it. The brief is built deterministically; the local model may polish it, but its version is used only if every time, percentage and amount survived, and markdown/emoji are stripped.

**ADR-18 Calendars come in through `.ics`, not credentials.** Google, Outlook and Apple all export `.ics`, so import needs no account or key. The parser is stdlib, expands simple recurrences within bounds (horizon 120 days, 200 occurrences, 100k iterations), is idempotent, size-limited, and treats a hostile rule as "keep the first occurrence". Time zones other than UTC and local are not converted (documented limit).

**ADR-19 Backups are encrypted before they exist on disk.** AES-256-GCM, key from a passphrase via scrypt, header authenticated. SQLite is copied with its backup API. Restore writes only into a new empty folder, rejects traversal, absolute paths and links in the archive, and integrity-checks the database. No passphrase is stored anywhere; passphrases are only read from a hidden prompt.

**ADR-20 Semantic search is optional and calibrated.** Local `nomic-embed-text` vectors are fused with keyword results by reciprocal rank; if the model is missing the system is exactly keyword search, with a cooldown so a missing model costs nothing. The cutoff (floor 0.50, within 0.08 of the best match) was measured on real scores, because no single threshold separated relevant (0.48-0.71) from unrelated (0.43-0.50) text.

**ADR-21 Chat streams progress, not tokens.** The waits are in tool loops, so `/api/chat/stream` sends route / step / tool events and then the full reply. Unexpected failures return a generic message and the detail goes to the audit log, never to the browser.

**ADR-22 The database upgrades itself, forward only.** `init_db` creates new tables, adds any column a model gained since the file was created (with its default), records `PRAGMA user_version`, and refuses to open a database written by a newer AURA. Verified on a copy of the real database. Data-changing migrations go in `db.MIGRATIONS`.

**ADR-23 Privacy is a property of items, not just of text.** Events, tasks, jobs and drafts carry a `private` flag, set automatically when their text trips the router (including imported calendar entries) and togglable from the dashboard. Flagged items are withheld from Claude whole; their ids and dates stay visible so the model knows something is there.

**ADR-24 The router normalises before it matches.** NFKC, zero-width and soft-hyphen removal, whitespace collapse; topics match common endings ("bank", "banks", "banking", "bank's"); a built-in baseline of sensitive topics is merged with your list (opt out with `privacy.disable_baseline`); secrets cover keys, tokens, JWTs, private keys and passwords. A false positive costs a local answer; a miss leaks, so the bias is deliberate (`river bank` stays local).

**ADR-25 Voice is local end to end.** Push-to-talk records in the browser, the server decodes (PyAV, written against its stable API after the library's own decoder failed on current PyAV) and transcribes with faster-whisper on the CPU; audio is not written to disk. The model is fetched only by `voice-setup`, never implicitly. Spoken replies use only on-device voices because some browser voices stream text to an online service. Wake word and speaker verification are not built: always-on listening and voice-as-authentication are weaker than a button press plus the approval queue.

**ADR-26 Web lookups are opt-in, narrow and audited.** Off by default and hidden from the model. When on: three fixed https hosts, search words only, private queries refused, size and time limits, each request in the audit log, and only short factual fields returned (job descriptions are dropped as untrusted text). Public web results are exempt from the privacy screen, which exists for your data.

**ADR-27 The phone channel is thin by construction.** Telegram servers see its traffic, so: one allowed chat id; no free text reaches the assistant; messages carry no private detail; only `PHONE_APPROVE_TOOLS` (default `forget`, `delete_event`) can be approved from the phone, never outward actions like sending mail; `/pause` works from the phone, resuming does not. Without a token and chat id nothing runs.

**ADR-28 The privacy gate has two layers, because keywords alone do not work.** `evals/privacy_eval.py` measured the keyword router on labelled phrases: after I tuned its vocabulary it kept 98% of those phrases local, but on a held-out set written afterwards (phrasings like "I get dizzy whenever I stand up") it kept **7%**. The fix is `core/gate.py`: the keyword router runs first, then the local model (`core/semantic_privacy.py`, structured JSON output, temperature 0, no thinking, cached, about 0.5 s) reads whatever it cleared and may only move it to the local route. Measured end to end: 66/66 and 39/39 on the tuned sets; **93% recall (39/42) with 0 false positives on the held-out set**, which is the realistic figure (the three misses were added to the vocabulary afterwards, so that set is now partly contaminated). Default is *strict*: if the check cannot run, the message is treated as private, which means an error instead of a leak when Ollama is off (`AURA_PRIVACY_STRICT=false` relaxes it to keywords only). The gate is used everywhere text can leave: chat, stored memories and items, writing samples, web search words, phone reminders.

**ADR-29 Measure, then optimise; keep the measuring tools.** `evals/` holds four scripts that produced the numbers in these decisions: `privacy_eval.py` (keyword router, tuned vs held-out phrases), `semantic_eval.py` (local-model privacy check, `--combined` for the real gate), `tooluse_eval.py` (16 commands through the real agent loop on the local model, checked against database outcomes) and `perf_check.py` (large synthetic dataset). With 5,000 memories, 3,000 events, 2,000 tasks and 10,000 chat messages every dashboard query is under 40 ms and a backup takes 1.8 s. The one slow spot was meaning-based search (720 ms, pure-Python vectors on every query): it now ranks with a cached NumPy matrix (36 ms), rebuilt only when stored vectors change, and falls back to pure Python without NumPy. Private memories are excluded while ranking, not afterwards, so they cannot crowd visible results out of the candidate list. Local tool use went from 12/16 to 16/16 by giving the model a real date table and telling it to look ids up and call approval-gated tools directly.

## 5. Threat model (Phase 1)
| Threat | Mitigation | Residual risk |
|---|---|---|
| Private data sent to Claude | Router, redaction, private memory excluded from tool results, redacted history, audit log | Keyword rules can miss novel phrasing |
| Prompt injection (note, later email/web) | Data-not-instructions rule; tier-2 approval; unknown tools rejected | Auto tier-1 actions (remember, create event) can still be triggered; reversible and logged |
| Malicious web page calls localhost | Host + Origin checks, strict CORS | Local malware is out of scope |
| Runaway tool loop / cost | `MAX_STEPS`, `max_tokens`, effort `medium`, daily + monthly spend caps | Price table is a snapshot and can drift |
| Agent misbehaving / hung | Kill switch (button or `PAUSED` file) | Does not stop a request already in flight |
| Writing samples leaking private details | Private flag, redaction, truncation, local-only guide generation | The guide itself is sent to Claude; it describes style, but review it |
| Lost audit trail | Log written before each cloud call | Not tamper-proof (a local file you own) |
| Disk theft | Planned VeraCrypt vault for `AURA-data` | Not done yet |
| Private calendar/task/job text sent to Claude via tool results | Per-item screening of tool results (ADR-15), regression-tested for every read tool | Free text with no keyword from your never-send list is not detected |
| Malicious `.ics` (huge rules, odd dates, HTML titles) | Size limit, bounded expansion, hostile rules degrade to one event, text stored inert and rendered with `textContent` | Time-zone conversion is not done |
| Hostile or corrupt backup file | Authenticated encryption; restore rejects unsafe paths and links, needs an empty target, checks DB integrity | A backup made while compromised restores the compromise |
| Prompt injection through a calendar entry or note | Data-not-instructions rule, tier gate in `tools.execute`, local and cloud routes share it | Auto tier-1 actions can still be triggered (reversible, logged) |
| Dashboard XSS | No HTML sinks (tested), no inline scripts, nothing loaded from the internet | |
| Telegram account or bot token compromised | One allowed chat id; phone can only approve a short low-risk list; sending and other outward actions are dashboard-only; kill switch can be turned on, not off, from the phone; no private text in messages | An attacker with your Telegram could approve `forget`/`delete_event` and see reminder text that passed the screen |
| Web search poisoning / prompt injection from job or place results | Short factual fields only, descriptions dropped, results treated as data, tier gate unchanged | A hostile title can still be read by the model |
| Searches revealing something private | Private queries refused; lookups off by default; every request audited | Search words reach OpenStreetMap/Remotive/Arbeitnow when enabled |
| Voice: recording stored or sent | Decoded in memory, transcribed locally, nothing written (tested) | Browser may keep the microphone permission you grant |
| Keyword filter evaded by disguise (fullwidth, zero-width, extra spaces) | Normalisation before matching, tested with evasion cases | |
| Private message phrased without any keyword | Local-model semantic check (ADR-28), measured at 93% on unseen phrasings with no false positives; strict mode on failure | About 1 in 14 unusual private phrasings may still go to Claude; other languages are untested. Use PRIV / LOCAL ONLY for certainty |
| An adversarial message tells the local checker to answer "not sensitive" | The checker only decides routing and returns constrained JSON; keyword and secret layers run first and are not model-based | A cleverly crafted message could fool the small model |

## 6. Testing strategy
Unit tests on services; the agent loop with a scripted fake Claude (asserts what the model is sent); HTTP tests for the security guards and the approval flow. Run: `cd backend && ../.venv/Scripts/python -m pytest -q tests`.

## 7. Known gaps / next
- Google Calendar provider and Gmail (needs your OAuth keys; Google vs Outlook undecided)
- Semantic memory via local embeddings
- Non-English privacy topics (the baseline list is English)
- Speaker verification and wake word (see ADR-25 for why they are not first)
- Gmail / Outlook `MailProvider` (needs your choice and keys), inbox triage
- Use draft edits to refresh the style guide automatically
- VeraCrypt vault; streaming responses
- Local-model tool use (private route currently answers with memory context but cannot act)
