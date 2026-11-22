"""Proton: a local, Alexa-style voice assistant for this PC.

Pipeline: wake word -> record until silence -> offline speech-to-text -> understand (rules first,
local LLM second) -> run a skill (with confirmation for risky ones) -> offline text-to-speech.
"""
__version__ = "2.0.0"
