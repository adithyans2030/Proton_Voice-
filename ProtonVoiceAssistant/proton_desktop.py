"""Start Proton with the desktop robot.

    pythonw proton_desktop.py        (no console window; what auto-start uses)
    python -m proton --help          (other modes: headless, text, simulate, mic-test, ...)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proton.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(["run"]))
