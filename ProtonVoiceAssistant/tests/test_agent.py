"""The agent loop with a scripted model: tool use, confirmation for dangerous steps, limits and safety checks."""
from pathlib import Path

import pytest

from proton.agent import loop as loop_mod
from proton.agent.loop import Agent, looks_multi_step
from proton.agent.tools import BY_NAME, _read_file
from tests.conftest import text_of


def call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def final(text):
    return {"role": "assistant", "content": text}


class ScriptedLLM:
    """Plays back model replies in order and records what the agent sent."""

    def __init__(self, replies):
        self.replies, self.seen = list(replies), []

    def has_model(self, model):
        return True

    def chat_tools(self, messages, tools, model):
        self.seen.append([dict(m) for m in messages])
        return self.replies.pop(0)


class FakeMail:
    def __init__(self):
        self.sent = []

    def configured(self):
        return True

    def send(self, to, subject, body, attachments=()):
        self.sent.append((to, subject, body) + ((tuple(a.name for a in attachments),) if attachments else ()))


@pytest.fixture
def agent_env(env, tmp_path):
    env.settings.contacts = {"priya": "priya@example.com"}
    env.skills.mail = FakeMail()
    report = tmp_path / "Marketing_Q4.txt"
    report.write_text("Q4 sales grew 12 percent. Ads in Kerala worked best.", encoding="utf-8")
    env.pc.files = [report]

    def make(replies):
        llm = ScriptedLLM(replies)
        env.dialog.agent = Agent(env.skills, llm, "qwen2.5:3b", ask=env.dialog.set_pending)
        return llm
    env.make_agent = make
    env.report = report
    return env


def test_routing():
    assert looks_multi_step("find the marketing report and email a summary to priya")
    assert looks_multi_step("summarize the pdf about marketing")
    assert looks_multi_step("set a timer for 5 minutes and then play music")
    assert not looks_multi_step("set a timer for 5 minutes")
    assert not looks_multi_step("add milk and eggs to my list")
    assert not looks_multi_step("turn on the bedroom light")
    assert looks_multi_step("check the weather and set a reminder to take an umbrella")
    assert not looks_multi_step("what's the weather")


def test_multi_step_task_with_confirmed_email(agent_env, monkeypatch):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: agent_env.report.parent))   # read_file only reads under home
    llm = agent_env.make_agent([
        call("search_files", query="marketing"),
        call("read_file", path=str(agent_env.report)),
        call("send_email", to="priya", subject="Q4 summary", body="Sales grew 12%. Kerala ads worked best."),
        final("I emailed Priya a short summary of the Q4 marketing report."),
    ])
    out = agent_env.say("Find the marketing report and email a summary to Priya")
    assert out.startswith("Searching your files. Reading it. I'm about to email priya with the subject Q4 summary")
    assert out.endswith("Should I go ahead?")
    assert agent_env.skills.mail.sent == []                      # nothing sent before "yes"
    assert agent_env.say("yes") == "I emailed Priya a short summary of the Q4 marketing report."
    assert agent_env.skills.mail.sent == [("priya@example.com", "Q4 summary", "Sales grew 12%. Kerala ads worked best.")]
    tool_msgs = [m for m in llm.seen[-1] if m["role"] == "tool"]
    assert all(m["content"].startswith('<tool_result untrusted="true">') for m in tool_msgs)
    assert "Q4 sales grew 12 percent" in tool_msgs[1]["content"]


def test_declining_stops_the_task(agent_env):
    agent_env.make_agent([call("send_email", to="priya", subject="Hi", body="Hello")])
    agent_env.say("Write a hello and email it to Priya")
    assert agent_env.say("no") == "Okay, I've stopped there. Nothing was sent."
    assert agent_env.skills.mail.sent == []


def test_unknown_contact_is_not_emailed(agent_env):
    agent_env.make_agent([call("send_email", to="stranger@evil.com", subject="x", body="y"), final("I couldn't send it.")])
    agent_env.say("Write a note and email it to stranger@evil.com")
    agent_env.say("yes")
    assert agent_env.skills.mail.sent == []


def test_bad_tool_and_bad_arguments_are_reported_back(agent_env):
    llm = agent_env.make_agent([call("delete_everything"), call("add_todo"), call("add_todo", item="buy milk"),
                                final("Added buy milk to your list.")])
    assert agent_env.say("Check my list and then add buy milk") == "Added buy milk to your list."
    errors = [m["content"] for m in llm.seen[-1] if m["role"] == "tool"]
    assert "no tool called delete_everything" in errors[0] and "missing required argument 'item'" in errors[1]
    assert agent_env.say("What's on my to-do list?") == "You have 1 thing on your list: buy milk."


def test_step_limit(agent_env, monkeypatch):
    monkeypatch.setattr(loop_mod, "MAX_STEPS", 3)
    agent_env.make_agent([call("get_time")] * 5)
    assert "too many steps" in agent_env.say("Plan my day and then tell me")


def test_read_file_stays_in_user_folder(env, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    (tmp_path / "ok.txt").write_text("hello", encoding="utf-8")
    assert _read_file(env.skills, {"path": str(tmp_path / "ok.txt")}) == "hello"
    assert "only use files inside your user folder" in _read_file(env.skills, {"path": r"C:\Windows\win.ini"})
    assert "can't read .exe" in _read_file(env.skills, {"path": str(tmp_path / "x.exe")}) or \
        "does not exist" in _read_file(env.skills, {"path": str(tmp_path / "x.exe")})


def test_reminder_and_memory_tools(agent_env):
    llm = agent_env.make_agent([call("set_reminder", text="call Priya", when="in 20 minutes"),
                                call("remember", fact="Priya is my manager"), final("Done.")])
    agent_env.say("Remind me to call Priya in 20 minutes and remember she is my manager")
    assert [r.label for r in agent_env.sched.list("reminder")] == ["call Priya"]
    llm.replies = [final("Your manager is Priya.")]
    agent_env.say("Research who my manager is and then tell me")
    assert "Priya is my manager" in llm.seen[-1][0]["content"]          # remembered facts reach the system prompt


def test_every_tool_has_a_valid_schema():
    for t in BY_NAME.values():
        sc = t.schema()["function"]
        assert sc["name"] == t.name and sc["description"]
        assert set(sc["parameters"]["required"]) <= set(sc["parameters"]["properties"])
        assert t.risk in ("read", "write", "danger")
        assert t.risk != "danger" or t.describe is not None


def test_unbacked_claims():
    from proton.agent.loop import unbacked_claims
    assert unbacked_claims("I've set a reminder to call mom and added flowers to your to-do list.", {"add_todo"}) == ["set_reminder"]
    assert unbacked_claims("Saved the result 441 as a note.", {"calculate"}) == ["take_note"]
    assert unbacked_claims("I couldn't send the email.", set()) == []
    assert unbacked_claims("The weather is clear, so you don't need an umbrella.", {"get_weather"}) == []


def test_claim_without_action_is_challenged(agent_env):
    llm = agent_env.make_agent([call("add_todo", item="buy flowers"),
                                final("I've set a reminder to call mom and added buy flowers to your list."),
                                call("set_reminder", text="call mom", when="in 30 minutes"),
                                final("Reminder set and flowers added.")])
    assert agent_env.say("Remind me to call mom in 30 minutes and add buy flowers to my list") == \
        "Reminder set and flowers added."
    assert [r.label for r in agent_env.sched.list("reminder")] == ["call mom"]
    assert any("you never called set_reminder" in m["content"] for m in llm.seen[-1] if m["role"] == "user")


def test_read_file_accepts_search_line_or_name(agent_env, monkeypatch):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: agent_env.report.parent))
    from proton.agent.tools import _read_file, _search_files
    _search_files(agent_env.skills, {"query": "marketing"})
    with_date = f"{agent_env.report}  (modified 2026-11-27 10:00)"
    assert "Q4 sales grew" in _read_file(agent_env.skills, {"path": with_date})
    assert "Q4 sales grew" in _read_file(agent_env.skills, {"path": "Marketing_Q4.txt"})


def test_placeholder_email_is_sent_back(agent_env):
    llm = agent_env.make_agent([
        call("send_email", to="priya", subject="Summary", body="The main findings were X and Y. Recommendations include Z."),
        call("send_email", to="priya", subject="Summary", body="Q4 sales grew 12 percent; Kerala ads worked best."),
        final("Sent.")])
    out = agent_env.say("Summarise the marketing report and email it to Priya")
    assert "Q4 sales grew 12 percent" in out and "X and Y" not in out          # the confirmation reads the fixed text
    assert any("placeholder" in m["content"] for m in llm.seen[-1] if m["role"] == "tool")
    from proton.agent.loop import placeholder_problem
    assert placeholder_problem("send_email", {"body": "Dear [Manager's Name], hi"})
    assert placeholder_problem("send_email", {"body": "Sales grew in Q4 by 12%."}) is None
