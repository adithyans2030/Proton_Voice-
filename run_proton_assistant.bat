@echo off
rem Start Proton with the desktop robot (status messages in this window).
cd /d "%~dp0ProtonVoiceAssistant"
"%LOCALAPPDATA%\Proton\venv\Scripts\python.exe" -m proton headless
