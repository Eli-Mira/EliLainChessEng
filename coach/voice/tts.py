"""Speak text with whatever is available; never crash the coach.

Backend order: pyttsx3 (offline, cross-platform), then espeak / say
subprocesses, then a printed transcript. TTS is a nice-to-have -- a
missing voice must not stop the engine loop.
"""

import shutil
import subprocess
import sys


def choose_backend():
    try:
        import pyttsx3  # noqa: F401
        return "pyttsx3"
    except ImportError:
        pass
    if shutil.which("espeak"):
        return "espeak"
    if sys.platform == "darwin" and shutil.which("say"):
        return "say"
    return None


def speak(text, backend=None):
    backend = backend if backend is not None else choose_backend()
    if backend == "pyttsx3":
        import pyttsx3
        engine = pyttsx3.init()
        engine.say(text)
        engine.runAndWait()
    elif backend == "espeak":
        subprocess.run(["espeak", text], check=False)
    elif backend == "say":
        subprocess.run(["say", text], check=False)
    else:
        print(f"[voice] {text}")
