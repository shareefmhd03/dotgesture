"""Tiny file-based control channel so other programs (the DotDeck card) can see and steer DotGesture.

run/status.json  — written by the app about once a second
run/command      — one word written by others; the app reads and deletes it
"""
import json
import os
import time

from .config import APP_DIR

RUN_DIR = os.path.join(APP_DIR, "run")
STATUS_PATH = os.path.join(RUN_DIR, "status.json")
COMMAND_PATH = os.path.join(RUN_DIR, "command")
COMMANDS = ["show", "hide", "pause", "resume", "toggle_pause", "camera_on", "camera_off", "quit"]


def write_status(data):
    """Returns False if it couldn't be written this time (the next second's write will be).
    Replacing the file fails while DotDeck happens to be reading it (Windows won't replace
    an open file), so try a few times, and never let that become an error."""
    try:
        os.makedirs(RUN_DIR, exist_ok=True)
        tmp = STATUS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError:
        return False
    for _ in range(5):
        try:
            os.replace(tmp, STATUS_PATH)
            return True
        except OSError:
            time.sleep(0.02)
    return False


def read_status():
    try:
        with open(STATUS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def clear_status():
    try:
        os.remove(STATUS_PATH)
    except OSError:
        pass


def send_command(word):
    os.makedirs(RUN_DIR, exist_ok=True)
    with open(COMMAND_PATH, "w", encoding="utf-8") as f:
        f.write(word)


def take_command():
    try:
        with open(COMMAND_PATH, encoding="utf-8") as f:
            word = f.read().strip()
        os.remove(COMMAND_PATH)
        return word
    except OSError:
        return None


def running_instance():
    """Status of another live DotGesture window, or None."""
    st = read_status()
    if not st or time.time() - st.get("time", 0) > 4 or st.get("exited"):
        return None
    try:
        import psutil
        if not psutil.pid_exists(st.get("pid", -1)):
            return None
    except ImportError:
        pass
    return st
