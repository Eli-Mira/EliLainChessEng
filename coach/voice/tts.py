"""Speak text with whatever is available; never crash the coach.

Backend order: pyttsx3 (offline, cross-platform), Windows SAPI via
PowerShell (built into Windows, zero install), espeak / say subprocesses,
then a printed transcript. TTS is a nice-to-have -- a missing voice must
not stop the engine loop.
"""

import shutil
import subprocess
import sys
import threading


def choose_backend():
    try:
        import pyttsx3  # noqa: F401
        return "pyttsx3"
    except ImportError:
        pass
    if sys.platform == "win32" and shutil.which("powershell"):
        return "sapi"
    if shutil.which("espeak"):
        return "espeak"
    if sys.platform == "darwin" and shutil.which("say"):
        return "say"
    return None


def _speak_sapi(text):
    # Escape single quotes for PowerShell single-quoted literal.
    safe = str(text).replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.Speak('{safe}')"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )


def speak(text, backend=None, async_mode=False):
    backend = backend if backend is not None else choose_backend()

    def _run():
        if backend == "pyttsx3":
            import pyttsx3
            engine = pyttsx3.init()
            engine.say(text)
            engine.runAndWait()
        elif backend == "sapi":
            _speak_sapi(text)
        elif backend == "espeak":
            subprocess.run(["espeak", text], check=False)
        elif backend == "say":
            subprocess.run(["say", text], check=False)
        else:
            print(f"[voice] {text}")

    if async_mode and backend in ("pyttsx3", "sapi", "espeak", "say"):
        threading.Thread(target=_run, daemon=True).start()
    else:
        _run()
