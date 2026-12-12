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

## 6. Testing strategy
Unit tests on services; the agent loop with a scripted fake Claude (asserts what the model is sent); HTTP tests for the security guards and the approval flow. Run: `cd backend && ../.venv/Scripts/python -m pytest -q tests`.

## 7. Known gaps / next
- Google Calendar provider and Gmail (needs your OAuth keys; Google vs Outlook undecided)
- Semantic memory via local embeddings
- Gmail / Outlook `MailProvider` (needs your choice and keys), inbox triage
- Use draft edits to refresh the style guide automatically
- VeraCrypt vault; streaming responses
- Local-model tool use (private route currently answers with memory context but cannot act)
