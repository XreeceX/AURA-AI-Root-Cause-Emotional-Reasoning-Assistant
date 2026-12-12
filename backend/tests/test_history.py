from app.core import llm
from app.services import agent

from conftest import ScriptedClaude, text_resp


def test_history_returns_one_conversation_in_order(client, db, monkeypatch):
    agent.chat(db, "Plan my Saturday", "conv-a", claude_create=ScriptedClaude(text_resp("Park, then lunch.")))
    agent.chat(db, "Suggest a film", "conv-a", claude_create=ScriptedClaude(text_resp("Try a comedy.")))
    agent.chat(db, "Different chat", "conv-b", claude_create=ScriptedClaude(text_resp("Hello.")))
    rows = client.get("/api/chat/history", params={"session_id": "conv-a"}).json()
    assert [(r["role"], r["text"]) for r in rows] == [
        ("user", "Plan my Saturday"), ("assistant", "Park, then lunch."), ("user", "Suggest a film"), ("assistant", "Try a comedy.")]
    assert {r["route"] for r in rows} == {"claude"}


def test_history_shows_private_messages_to_you_exactly_as_written(client, db, monkeypatch):
    monkeypatch.setattr(llm, "chat_local", lambda req: {"content": "Rest and drink water."})
    agent.chat(db, "My medication makes me dizzy", "conv-p", claude_create=ScriptedClaude())
    rows = client.get("/api/chat/history", params={"session_id": "conv-p"}).json()
    assert rows[0]["text"] == "My medication makes me dizzy" and rows[0]["route"] == "local"


def test_history_limit_and_unknown_session(client, db):
    for i in range(5):
        agent.chat(db, f"message {i}", "conv-l", claude_create=ScriptedClaude(text_resp(f"reply {i}")))
    rows = client.get("/api/chat/history", params={"session_id": "conv-l", "limit": 3}).json()
    assert [r["text"] for r in rows] == ["reply 3", "message 4", "reply 4"]  # the most recent three, oldest first
    assert client.get("/api/chat/history", params={"session_id": "nope"}).json() == []
    assert client.get("/api/chat/history").status_code == 422  # session_id is required
