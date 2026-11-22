"""Start Proton at login via the per-user Run registry key (no admin rights needed)."""
from __future__ import annotations

import sys
import winreg
from pathlib import Path

KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "ProtonAssistant"
PROJECT = Path(__file__).resolve().parent.parent


def command() -> str:
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return f'"{pythonw if pythonw.exists() else exe}" "{PROJECT / "proton_desktop.py"}"'


def current() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as k:
            return winreg.QueryValueEx(k, NAME)[0]
    except FileNotFoundError:
        return None


def main(action: str) -> int:
    if action == "status":
        print(current() or "not installed")
        return 0
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as k:
        if action == "install":
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, command())
            print("Proton will start when you log in:", command())
        else:
            try:
                winreg.DeleteValue(k, NAME)
                print("Removed from start-up.")
            except FileNotFoundError:
                print("It wasn't set to start at login.")
    return 0
