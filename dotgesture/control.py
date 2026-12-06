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
    os.makedirs(RUN_DIR, exist_ok=True)
    tmp = STATUS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, STATUS_PATH)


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
