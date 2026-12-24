"""Long-term memory: the store, recall by meaning, conversation history, and learning as you talk."""
import json
from datetime import datetime, timedelta

import numpy as np
import pytest

from proton.memory.learner import Learner, clean_fact, worth_checking
from proton.memory.store import MemoryStore
from proton.nlu.parse import normalize
from proton.nlu.rules import parse
from tests.conftest import NOW


class WordVectors:
    """A tiny stand-in for bge-small: related words share a dimension, so meaning-search can be tested."""
    GROUPS = [{"birthday", "born", "birthdays"}, {"anu", "sister"}, {"manager", "boss", "priya"},
              {"tea", "coffee", "drink"}, {"march"}, {"movie", "film", "watch"}, {"python", "code"}]
    failed = False

    def embed(self, texts):
        out = []
        for t in texts:
            words = set(t.lower().replace("'s", "").replace("?", "").replace(".", "").split())
            v = np.array([len(words & g) for g in self.GROUPS] + [0.01], dtype=np.float32)
            out.append(v / np.linalg.norm(v))
        return np.array(out)


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "memory.db", embedder=WordVectors(), now=lambda: NOW)


# ── store ────────────────────────────────────────────────────────────────────

def test_facts_dedupe_update_delete(store):
    fid, new = store.add_fact("My sister Anu's birthday is in March")
    assert new
    assert store.add_fact("my sister anu's birthday is in march.") == (fid, False)    # same fact
    store.update_fact(fid, "My sister Anu's birthday is on 3 March")
    assert [r["text"] for r in store.facts()] == ["My sister Anu's birthday is on 3 March"]
    store.delete_fact(fid)
    assert store.facts() == []


def test_recall_by_meaning(store):
    store.add_fact("My sister Anu's birthday is in March")
    store.add_fact("My boss is Priya")
    store.add_fact("I drink tea, not coffee")
    store.add_fact("I study at Christ University")
    hits = store.similar_facts("When was Anu born?", k=2)
    assert hits[0][1] == "My sister Anu's birthday is in March"        # shares no words, matches in meaning
    rel = store.relevant_facts("Who is my manager?")
    assert "My boss is Priya" in rel and "I drink tea, not coffee" in rel     # relevant + the newest few


def test_word_matching_fallback(tmp_path):
    s = MemoryStore(tmp_path / "m.db", embedder=None, now=lambda: NOW)
    s.add_fact("My manager is Priya")
    s.add_fact("I prefer tea over coffee")
    assert s.similar_facts("who is my manager", k=1)[0][1] == "My manager is Priya"


def test_conversation_log_search_and_dates(tmp_path):
    clock = {"now": NOW - timedelta(days=1, hours=2)}
    s = MemoryStore(tmp_path / "m.db", embedder=WordVectors(), now=lambda: clock["now"])
    s.log_turn("Suggest a movie for tonight", "Try Interstellar, it's a great film.", "chat")
    clock["now"] = NOW
    s.log_turn("Write a python script", "Done, it's open in VS Code.", "agent", "create_document(title=x)")
    assert [r["user"] for r in s.turns()] == ["Write a python script", "Suggest a movie for tonight"]
    [hit] = s.search_turns("what film did you recommend", k=1)
    assert "Interstellar" in hit["reply"]
    yesterday = datetime.combine(NOW.date() - timedelta(days=1), datetime.min.time())
    assert [r["user"] for r in s.turns(since=yesterday, until=yesterday + timedelta(days=1))] == ["Suggest a movie for tonight"]
    assert s.turns()[0]["actions"] == "create_document(title=x)"


def test_pause_prune_and_import(tmp_path):
    clock = {"now": NOW - timedelta(days=100)}
    s = MemoryStore(tmp_path / "m.db", embedder=None, retention_days=90, now=lambda: clock["now"])
    s.log_turn("old question", "old answer", "chat")
    clock["now"] = NOW
    s.set_paused(True)
    s.log_turn("secret stuff", "ok", "chat")                    # not stored while paused
    s.set_paused(False)
    s.log_turn("new question", "new answer", "chat")
    assert s.prune() == 1
    assert [r["user"] for r in s.turns()] == ["new question"]
    old = tmp_path / "memory.json"
    old.write_text(json.dumps({"facts": ["My manager is Priya", "I like tea"]}), encoding="utf-8")
    assert s.import_json_facts(old) == 2 and not old.exists()


# ── learning ─────────────────────────────────────────────────────────────────

def test_learning_filters():
    assert worth_checking("My sister Anu's birthday is on 3 March")
    assert not worth_checking("What is the capital of France")          # nothing about the user
    assert not worth_checking("I'm bored")                              # too short
    assert clean_fact("My bank PIN is 4821") is None
    assert clean_fact("My password is hunter2") is None
    assert clean_fact("My card number is 4111111111111111") is None
    assert clean_fact("Where is my phone?") is None
    assert clean_fact("I work at Infosys in Bangalore.") == "I work at Infosys in Bangalore"


class LearnLLM:
    def __init__(self, answers):
        self.answers, self.prompts = list(answers), []

    def structured(self, system, prompt, schema, model=None, **k):
        self.prompts.append(prompt)
        return self.answers.pop(0)


def test_learner_adds_updates_and_tells(store):
    told = []
    llm = LearnLLM([{"facts": [{"text": "My manager is Priya", "replaces": 0},
                               {"text": "My bank PIN is 1234", "replaces": 0}]},
                    {"facts": []}])
    learner = Learner(store, llm, "qwen2.5:3b", notify=told.append)
    learner.observe("My manager Priya wants the report by Friday", "I'll note that.", background=False)
    assert [r["text"] for r in store.facts()] == ["My manager is Priya"]      # the PIN was dropped
    assert told == ["Remembered: My manager is Priya."]
    fid = store.facts()[0]["id"]
    llm.answers = [{"facts": [{"text": "My manager is now Rahul", "replaces": fid}]}]
    learner.observe("My boss changed, my new manager is Rahul", "Got it.", background=False)
    assert [r["text"] for r in store.facts()] == ["My manager is now Rahul"]   # updated, not duplicated
    assert told[-1] == "Updated: My manager is now Rahul."
    assert f"[{fid}] My manager is Priya" in llm.prompts[-1]                  # it saw what it already knew


def test_learner_respects_pause_and_switch(store):
    llm = LearnLLM([{"facts": [{"text": "I live in Kochi", "replaces": 0}]}])
    store.set_paused(True)
    Learner(store, llm, "m").observe("I moved and I live in Kochi now", "Nice.", background=False)
    assert llm.prompts == []
    store.set_paused(False)
    Learner(store, llm, "m", enabled=False).observe("I moved and I live in Kochi now", "Nice.", background=False)
    assert llm.prompts == []


# ── through the dialog ───────────────────────────────────────────────────────

def test_dialog_logs_turns_and_learns_from_chat(env):
    env.llm.learned = [{"facts": [{"text": "My sister Anu's birthday is on 3 March", "replaces": 0}]}]
    env.skills.learner = Learner(env.skills.memory, env.llm, "m")
    env.skills.learner.observe = lambda u, r, background=True: Learner.observe(env.skills.learner, u, r, background=False)
    env.say("What time is it?")                                        # a command: logged, not learned from
    env.say("My sister Anu's birthday is on 3 March, can you help me plan something?")
    rows = env.skills.memory.turns()
    assert [r["kind"] for r in rows] == ["chat", "skill"]
    assert rows[0]["reply"] == "Because of Rayleigh scattering Blue light scatters more."   # streamed text, complete
    assert [r["text"] for r in env.skills.memory.facts()] == ["My sister Anu's birthday is on 3 March"]
    assert len(env.llm.structured_calls) == 1
    assert env.say("What did you just learn?") == "Recently I learned: your sister Anu's birthday is on 3 March."
    assert env.say("Forget that") == "Forgotten: your sister Anu's birthday is on 3 March."


def test_chat_gets_relevant_memories(env):
    env.skills.memory.add_fact("My manager is Priya")
    env.say("Who is my manager?")
    assert "My manager is Priya" in env.llm.facts


def test_pause_and_resume_by_voice(env):
    assert env.say("Stop remembering").startswith("Okay, I've stopped remembering")
    env.say("What time is it?")
    assert env.skills.memory.turns() == []
    assert env.say("Start remembering again") == "I'm remembering again."
    env.say("What time is it?")
    assert len(env.skills.memory.turns()) == 2


def test_recall_yesterday(env):
    env.skills.memory.now = lambda: NOW - timedelta(days=1)
    env.skills.memory.log_turn("Suggest a movie for tonight", "Try Interstellar.", "chat")
    env.skills.memory.now = lambda: NOW
    seen = {}

    def gen(system, prompt, **k):
        seen["prompt"] = prompt
        return "Yesterday you asked for a movie and I suggested Interstellar."
    env.llm.generate = gen
    assert env.say("What did I ask you yesterday?") == "Yesterday you asked for a movie and I suggested Interstellar."
    assert "Suggest a movie for tonight" in seen["prompt"]
    assert env.say("What did we talk about last month?").startswith("Yesterday")  # within range too


@pytest.mark.parametrize("text,name", [
    ("What did I ask you yesterday?", "memory.recall"),
    ("What did we talk about this morning?", "memory.recall"),
    ("What was that movie you recommended?", "memory.recall"),
    ("Do you remember what I told you about Priya?", "memory.recall"),
    ("What did you just learn?", "memory.recent"),
    ("Stop remembering", "memory.pause"),
    ("Don't remember this", "memory.pause"),
    ("Start remembering again", "memory.resume"),
    ("What do you remember about me?", "memory.list"),
    ("Remember that I'm allergic to peanuts", "memory.add"),
    ("Remind me to call mom in 20 minutes", "reminder.set"),
])
def test_memory_phrasings(text, name):
    i = parse(normalize(text))
    assert i and i.name == name, f"{text!r} -> {i}"


def test_questions_are_not_learned_from():
    assert not worth_checking("What should I get my sister for her birthday?")
    assert worth_checking("My sister's birthday is on 3 March, can you help me plan something?")


def test_unrelated_update_does_not_overwrite(store):
    fid, _ = store.add_fact("My sister Anu's birthday is on 3 March")
    llm = LearnLLM([{"facts": [{"text": "I prefer tea over coffee", "replaces": fid}]}])     # model got it wrong
    Learner(store, llm, "m").observe("Also, I prefer tea over coffee these days", "Noted.", background=False)
    assert sorted(r["text"] for r in store.facts()) == ["I prefer tea over coffee", "My sister Anu's birthday is on 3 March"]


def test_learner_never_sees_the_assistant_reply(store):
    llm = LearnLLM([{"facts": []}])
    Learner(store, llm, "m").observe("My sister Anu loves painting a lot", "Get her a personalized easel!", background=False)
    assert "easel" not in llm.prompts[0]


def test_statement_is_not_turned_into_a_calendar_event(env):
    env.llm.rewrites["I work as a data analyst and I usually start work at 9"] = ("command", "add work to my calendar at 9")
    out = env.say("I work as a data analyst and I usually start work at 9")
    assert "calendar" not in out.lower()                                   # went to chat instead
    assert env.skills.memory.turns()[0]["kind"] == "chat"
    env.llm.rewrites["Put my dentist visit on the calendar for Monday at 10 am"] = (
        "command", "add dentist visit to my calendar on monday at 10 am")
    assert "Added my dentist visit to your calendar" in env.say("Put my dentist visit on the calendar for Monday at 10 am")
