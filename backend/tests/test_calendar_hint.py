from datetime import datetime

from app.services import agent


def test_calendar_hint_gives_real_dates_for_every_weekday():
    saturday = datetime(2026, 12, 12, 14, 0)
    hint = agent.calendar_hint(saturday)
    assert "Saturday 2026-12-12 14:00" in hint
    # the "Friday" that broke a model: the next one is the 18th, not the 11th
    assert "Fri 2026-12-18" in hint and "2026-12-11" not in hint
    assert "Sun 2026-12-13" in hint and "Sat 2026-12-26" in hint  # 14 days ahead
    assert len([p for p in hint.split("Upcoming days: ")[1].split(". ")[0].split(", ")]) == 14


def test_both_routes_use_the_hint(db, monkeypatch):
    from app.core import llm
    from conftest import ScriptedClaude, text_resp

    claude = ScriptedClaude(text_resp("ok"))
    agent.chat(db, "Plan my Saturday", "h1", claude_create=claude)
    assert "Upcoming days:" in claude.requests[0]["system"][-1]["text"]
    seen = []
    monkeypatch.setattr(llm, "chat_local", lambda req: seen.append(req["messages"][0]["content"]) or {"content": "ok"})
    agent.chat(db, "my medication plan", "h2", claude_create=ScriptedClaude())
    assert "Upcoming days:" in seen[0]


def test_rules_tell_the_model_not_to_ask_for_ids_or_permission():
    r = agent.AGENT_RULES
    assert "Never ask the user for an id" in r and "do not ask for permission in your reply" in r
