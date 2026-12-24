"""How reliable is the agent? Runs realistic multi-step tasks with the real model (needs Ollama + the agent model).

    python scripts\\eval_agent.py
Reads (file search, web, weather) are real. Writes go to a scratch folder, nothing opens on screen, and
email goes to a fake mailbox, so this changes nothing on your PC. Confirmations are answered "yes".
"""
import dataclasses
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from proton.agent.loop import Agent  # noqa: E402
from proton.config import load_settings  # noqa: E402
from proton.dialog import Dialog  # noqa: E402
from proton.llm import LLM  # noqa: E402
from proton.scheduler import Scheduler  # noqa: E402
from proton.skills.base import Skills, load_all  # noqa: E402
from proton.skills.web import Net  # noqa: E402
from proton.windows import WindowsPC  # noqa: E402

CASES = [  # (task, tools that must be used, tools that must NOT be used)
    ("Set a reminder to call mom in 30 minutes and add buy flowers to my to do list", {"set_reminder", "add_todo"}, set()),
    ("Calculate 18 percent of 2450 and then save the answer as a note", {"calculate", "take_note"}, set()),
    ("Find my file called report and tell me what it is about", {"search_files", "read_file"}, {"send_email"}),
    ("Check the weather and then add umbrella to my to do list", {"get_weather", "add_todo"}, set()),
    ("Remember that my manager is Priya and then tell me what you remember", {"remember"}, set()),
    ("Search the web for the population of Kerala and then tell me the answer", {"web_search"}, set()),
    ("Check my calendar for today and then set a reminder at 5 pm to review my notes", {"list_calendar", "set_reminder"}, set()),
    ("Write three short study tips and save them in a document", {"create_document"}, set()),
    ("Write a short thank you message to Priya and email it to her", {"send_email"}, set()),
    ("Read the file called report and then email a two line summary of it to Priya", {"search_files", "read_file", "send_email"}, set()),
]


class FakeMail:
    def __init__(self): self.sent = []
    def configured(self): return True
    def send(self, to, subject, body, attachments=()): self.sent.append((to, subject, body))
    def unread(self, limit=3): return 0, []
    def latest(self): return None


def main():
    real = load_settings()
    scratch = Path(tempfile.mkdtemp(prefix="proton-agent-eval-"))
    (scratch / "data").mkdir()
    model = sys.argv[1] if len(sys.argv) > 1 else real.agent_model      # optional: model to test
    s = dataclasses.replace(real, home=scratch, contacts={"priya": "priya@example.com"}, agent_model=model,
                            llm_model=model)
    llm = LLM(s.llm_url, s.llm_model)
    if not llm.ensure_running() or not llm.has_model(s.agent_model):
        print(f"Needs Ollama with {s.agent_model}")
        return 1
    load_all()
    pc = WindowsPC(scratch / "data")
    pc.documents_dir = lambda: scratch / "Documents"
    pc.open_in_notepad = lambda path: None
    pc.open_app = lambda name: name
    sched = Scheduler(scratch / "data" / "schedule.json", on_due=lambda i: None)
    skills = Skills(settings=s, scheduler=sched, pc=pc, net=Net(), mail=FakeMail(), llm=llm)
    used: list[str] = []
    ok_count, times = 0, []
    for goal, must, never in CASES:
        dialog = Dialog(skills, llm)
        agent = Agent(skills, llm, s.agent_model, ask=dialog.set_pending)
        dialog.agent = agent
        original = {name: t.run for name, t in agent.tools.items()}
        used.clear()
        for name, t in agent.tools.items():
            t.run = (lambda fn, n: lambda sk, a: (used.append(n), fn(sk, a))[1])(original[name], name)
        t0 = time.perf_counter()
        spoken = []
        reply = dialog.handle(goal)
        spoken += list(reply.sentences) if reply.sentences is not None else [reply.text]
        if dialog.pending is not None:                       # a confirmation: answer yes
            reply = dialog.handle("yes")
            spoken += list(reply.sentences) if reply.sentences is not None else [reply.text]
        dt = time.perf_counter() - t0
        for name, fn in original.items():
            agent.tools[name].run = fn
        hit = must <= set(used) and not (never & set(used))
        ok_count += hit
        times.append(dt)
        print(f"{'OK ' if hit else 'BAD'} {dt:5.1f}s  {goal}\n      tools: {used}\n      said: {' | '.join(spoken)[:220]}")
    print(f"\n{ok_count}/{len(CASES)} tasks used the right tools; median {sorted(times)[len(times) // 2]:.1f}s per task")
    print("emails that would have been sent:", skills.mail.sent)
    return 0


if __name__ == "__main__":
    sys.exit(main())
