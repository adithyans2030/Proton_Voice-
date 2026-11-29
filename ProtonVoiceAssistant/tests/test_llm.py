"""Ollama health handling: a damaged install is reported clearly, and Proton never starts Ollama mid-update."""
from types import SimpleNamespace

import pytest
import requests

from proton import llm as llm_mod
from proton.llm import LLM, OllamaBroken

BROKEN = ('{"error":"error starting llama-server: llama-server binary not found (checked: C:\\\\...\\\\llama-server.exe)"}')


def test_damaged_install_is_reported(monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: SimpleNamespace(status_code=500, text=BROKEN))
    with pytest.raises(OllamaBroken, match="installation is damaged"):
        LLM("http://127.0.0.1:11434", "gemma2:2b").generate("sys", "hi")


def test_dialog_speaks_the_damage_message(env, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: SimpleNamespace(status_code=500, text=BROKEN))
    env.dialog.llm = LLM("http://127.0.0.1:11434", "gemma2:2b")
    assert "installation is damaged" in env.say("Why is the sky blue?")
    assert "installation is damaged" in env.say("Make my computer go faster somehow")


def test_no_start_while_ollama_installer_runs(monkeypatch):
    started = []
    m = LLM("http://127.0.0.1:11434", "gemma2:2b")
    monkeypatch.setattr(m, "server_up", lambda: False)
    monkeypatch.setattr(llm_mod, "ollama_installer_running", lambda: True)
    monkeypatch.setattr(llm_mod.subprocess, "Popen", lambda *a, **k: started.append(a))
    assert m.ensure_running(wait=0.1) is False
    assert started == []


def test_installer_detection(monkeypatch):
    def fake_run(*a, **k):
        return SimpleNamespace(stdout='"OllamaSetup.tmp","4242","Console","1","12,000 K"\n"chrome.exe","1","Console","1","1 K"')
    monkeypatch.setattr(llm_mod.subprocess, "run", fake_run)
    assert llm_mod.ollama_installer_running() is True
    monkeypatch.setattr(llm_mod.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout='"chrome.exe","1"'))
    assert llm_mod.ollama_installer_running() is False
