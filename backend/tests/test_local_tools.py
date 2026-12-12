import json

from app.core import llm
from app.models import Memory
from app.services import agent, memory as mem, tools

from conftest import ScriptedClaude


class ScriptedLocal:
    """Scripted Ollama replies; records each request."""

    def __init__(self, *messages):
        self.queue, self.requests = list(messages), []

    def __call__(self, request):
        self.requests.append({"tools": request.get("tools"), "messages": list(request["messages"])})
        return self.queue.pop(0)


def call(name, args):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def test_private_request_can_act_locally_and_never_touches_claude(db, monkeypatch):
    local = ScriptedLocal(call("add_task", {"title": "Call about my bank loan"}), {"content": "Done, added the task."})
    monkeypatch.setattr(llm, "chat_local", local)
    claude = ScriptedClaude()
    out = agent.chat(db, "Add a task: call about my bank loan", "l1", claude_create=claude)
    assert out["route"] == "local" and out["reply"] == "Done, added the task."
    assert [c["tool"] for c in out["tool_calls"]] == ["add_task"]
    assert claude.requests == []
    assert tools.execute(db, "list_tasks", {}, cloud=False)["tasks"][0]["title"] == "Call about my bank loan"
    # ...while the same task is withheld if the cloud route ever asks for it
    assert tools.execute(db, "list_tasks", {}, cloud=True)["tasks"][0]["title"] == tools.WITHHELD
    # the tool result was fed back to the model as a tool message
    assert local.requests[1]["messages"][-1]["role"] == "tool"


def test_local_model_sees_private_memory_via_tools(db, monkeypatch):
    mem.remember(db, "My doctor is Dr Patel for the health check")
    local = ScriptedLocal(call("search_memory", {"query": "doctor"}), {"content": "Dr Patel."})
    monkeypatch.setattr(llm, "chat_local", local)
    agent.chat(db, "Who is my doctor? health question", "l2", claude_create=ScriptedClaude())
    tool_msg = local.requests[1]["messages"][-1]["content"]
    assert "Dr Patel" in tool_msg  # private memory is allowed on the local route


def test_local_tier2_still_needs_approval(db, monkeypatch):
    m = mem.remember(db, "secret health note")
    local = ScriptedLocal(call("forget", {"memory_id": m.id}), {"content": "Waiting for approval."})
    monkeypatch.setattr(llm, "chat_local", local)
    out = agent.chat(db, "forget my health note", "l3", claude_create=ScriptedClaude())
    assert len(out["pending_approvals"]) == 1
    assert db.get(Memory, m.id) is not None


def test_local_arguments_may_arrive_as_json_text(db, monkeypatch):
    local = ScriptedLocal({"content": "", "tool_calls": [{"function": {"name": "add_task", "arguments": json.dumps({"title": "bank errand"})}}]},
                          {"content": "ok"})
    monkeypatch.setattr(llm, "chat_local", local)
    agent.chat(db, "add task bank errand", "l4", claude_create=ScriptedClaude())
    assert tools.execute(db, "list_tasks", {}, cloud=False)["tasks"][0]["title"] == "bank errand"


def test_local_unknown_tool_is_reported_not_run(db, monkeypatch):
    local = ScriptedLocal(call("rm_rf", {"path": "/"}), {"content": "I could not do that."})
    monkeypatch.setattr(llm, "chat_local", local)
    out = agent.chat(db, "bank thing: wipe everything", "l5", claude_create=ScriptedClaude())
    assert "unknown tool" in local.requests[1]["messages"][-1]["content"]
    assert out["reply"] == "I could not do that."


def test_local_loop_has_a_step_limit(db, monkeypatch):
    local = ScriptedLocal(*[call("list_tasks", {}) for _ in range(agent.MAX_STEPS + 2)])
    monkeypatch.setattr(llm, "chat_local", local)
    out = agent.chat(db, "bank loop", "l6", claude_create=ScriptedClaude())
    assert "too many steps" in out["reply"]


def test_local_request_offers_all_tools_in_ollama_format(db, monkeypatch):
    local = ScriptedLocal({"content": "hi"})
    monkeypatch.setattr(llm, "chat_local", local)
    agent.chat(db, "bank hello", "l7", claude_create=ScriptedClaude())
    offered = {t["function"]["name"] for t in local.requests[0]["tools"]}
    assert offered == set(tools.REGISTRY) - tools.WEB_TOOLS  # web tools stay hidden while lookups are off
    assert local.requests[0]["tools"][0]["type"] == "function"
