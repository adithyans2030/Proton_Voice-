@echo off
rem Start Proton with the desktop robot, no console window.
cd /d "%~dp0ProtonVoiceAssistant"
start "" "%LOCALAPPDATA%\Proton\venv\Scripts\pythonw.exe" proton_desktop.py
