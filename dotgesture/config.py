"""Settings, profiles and custom-gesture storage (plain JSON next to the app)."""
import copy
import json
import os
import sys
import threading

FROZEN = bool(getattr(sys, "frozen", False))
if FROZEN:
    # Installed DotGesture.exe: bundled read-only files sit next to the exe (_internal),
    # settings and other writable files go to %APPDATA%\DotGesture.
    RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    APP_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "DotGesture")
    os.makedirs(APP_DIR, exist_ok=True)
else:
    APP_DIR = RES_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
GESTURES_PATH = os.path.join(APP_DIR, "custom_gestures.json")
_BUNDLED_MODEL = os.path.join(RES_DIR, "models", "hand_landmarker.task")
MODEL_PATH = _BUNDLED_MODEL if os.path.exists(_BUNDLED_MODEL) else os.path.join(APP_DIR, "models", "hand_landmarker.task")
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
             "hand_landmarker/float16/latest/hand_landmarker.task")

BUILTIN_GESTURES = [
    "point", "L", "pinch", "pinch_middle", "ok", "peace", "three", "four",
    "open_palm", "fist", "thumbs_up", "thumbs_down", "rock", "call", "love", "pinky",
]
SWIPES = ["swipe_left", "swipe_right", "swipe_up", "swipe_down", "swipe2_left", "swipe2_right"]

GESTURE_HELP = {
    "point": "Index finger up, others curled",
    "L": "Thumb and index out (L shape)",
    "pinch": "Thumb tip touches index tip",
    "pinch_middle": "Thumb tip touches middle tip, index up",
    "ok": "Thumb-index circle, other three up",
    "peace": "Index + middle up",
    "three": "Index + middle + ring up",
    "four": "Four fingers up, thumb tucked",
    "open_palm": "All five fingers open. Held still for half a second, it shows all apps (slide, fist to pick)",
    "fist": "All fingers curled. Made right after pointing at a title bar, it grabs that window instead (open the hand to drop)",
    "thumbs_up": "Only thumb out, pointing up",
    "thumbs_down": "Only thumb out, pointing down",
    "rock": "Index + pinky up",
    "call": "Thumb + pinky out (shaka)",
    "love": "Thumb + index + pinky out",
    "pinky": "Only pinky up",
    "swipe_left": "Fast move left with an open hand",
    "swipe_right": "Fast move right with an open hand",
    "swipe_up": "Fast move up with an open hand",
    "swipe_down": "Fast move down with an open hand",
    "swipe2_left": "Fast move left with two fingers up (peace sign)",
    "swipe2_right": "Fast move right with two fingers up (peace sign)",
}

TRIGGERS = ["tap", "hold", "repeat"]
ACTION_TYPES = ["hotkey", "key_hold", "mouse", "scroll", "app_switch", "type", "launch", "pause", "none"]

DEFAULT_CONFIG = {
    "settings": {
        "camera_index": 0,
        "auto_start": True,
        "show_preview": True,
        "stable_frames": 4,
        "release_frames": 4,
        "hold_ms": 600,
        "repeat_ms": 180,
        "pinch_on": 0.32,
        "pinch_off": 0.44,
        "custom_threshold": 0.18,
        "pointer_enabled": True,
        "pointer_gestures": ["point", "L", "pinch", "pinch_middle"],
        "pointer_mode": "trackpad",
        "sensitivity": 3.0,
        "acceleration": 2.5,
        "precision": 0.6,
        "pointer_jitter": 0.018,
        "pointer_grace_ms": 250,
        "finger_weight": 0.6,
        "box_left": 0.32, "box_right": 0.68, "box_top": 0.22, "box_bottom": 0.52,
        "smoothing": 1.2,
        "responsiveness": 15.0,
        "click_frames": 2,
        "click_rollback_ms": 150,
        "drag_start": 0.02,
        "drag_hold_ms": 300,
        "double_tap_ms": 700,
        "face_lock": False,
        "scroll_speed": 18.0,
        "swipe_gestures": ["open_palm"],
        "desktop_slide": True,
        "swipe_distance": 0.20,
        "swipe_window_ms": 300,
        "swipe_cooldown_ms": 900,
        "idle_fps": 6,
    },
    "profiles": {
        "default": [
            {"gesture": "pinch", "trigger": "tap", "action": "mouse", "value": "left:click_drag"},
            {"gesture": "pinch_middle", "trigger": "tap", "action": "mouse", "value": "right:click"},
            {"gesture": "peace", "trigger": "tap", "action": "scroll", "value": ""},
            {"gesture": "thumbs_up", "trigger": "repeat", "action": "hotkey", "value": "volumeup"},
            {"gesture": "thumbs_down", "trigger": "repeat", "action": "hotkey", "value": "volumedown"},
            {"gesture": "fist", "trigger": "hold", "action": "hotkey", "value": "playpause"},
            {"gesture": "swipe_left", "trigger": "tap", "action": "hotkey", "value": "alt+left"},
            {"gesture": "swipe_right", "trigger": "tap", "action": "hotkey", "value": "alt+right"},
            {"gesture": "swipe_up", "trigger": "tap", "action": "hotkey", "value": "win+tab"},
            {"gesture": "swipe_down", "trigger": "tap", "action": "hotkey", "value": "win+d"},
            # two-finger swipe = Back / Forward in browsers and Explorer, touchpad style
            # (the page follows the fingers: sliding right brings back the previous page)
            {"gesture": "swipe2_right", "trigger": "tap", "action": "hotkey", "value": "alt+left"},
            {"gesture": "swipe2_left", "trigger": "tap", "action": "hotkey", "value": "alt+right"},
            {"gesture": "rock", "trigger": "hold", "action": "hotkey", "value": "win+shift+s"},
            {"gesture": "open_palm", "trigger": "tap", "action": "app_switch", "value": ""},
            {"gesture": "call", "trigger": "hold", "action": "pause", "value": "", "hold_ms": 1500},
        ],
        "chrome.exe": [
            {"gesture": "swipe_left", "trigger": "tap", "action": "hotkey", "value": "ctrl+shift+tab"},
            {"gesture": "swipe_right", "trigger": "tap", "action": "hotkey", "value": "ctrl+tab"},
        ],
        "brave.exe": [
            {"gesture": "swipe_left", "trigger": "tap", "action": "hotkey", "value": "ctrl+shift+tab"},
            {"gesture": "swipe_right", "trigger": "tap", "action": "hotkey", "value": "ctrl+tab"},
        ],
        "msedge.exe": [
            {"gesture": "swipe_left", "trigger": "tap", "action": "hotkey", "value": "ctrl+shift+tab"},
            {"gesture": "swipe_right", "trigger": "tap", "action": "hotkey", "value": "ctrl+tab"},
        ],
        "powerpnt.exe": [
            {"gesture": "swipe_left", "trigger": "tap", "action": "hotkey", "value": "left"},
            {"gesture": "swipe_right", "trigger": "tap", "action": "hotkey", "value": "right"},
        ],
    },
}


SETTINGS_VERSION = 2
# Settings retuned in version 2. Older saved files stored every setting (not just the ones
# changed on purpose), so these are reset to the new defaults once, when upgrading.
RETUNED_V2 = ["sensitivity", "acceleration", "pointer_jitter", "smoothing", "responsiveness",
              "drag_hold_ms", "box_left", "box_right", "box_top", "box_bottom", "click_freeze_ms"]


class Config:
    """Thread-safe holder; the GUI edits and saves, the engine reads."""

    def __init__(self):
        self.lock = threading.RLock()
        self.data = copy.deepcopy(DEFAULT_CONFIG)
        self.custom = {}  # name -> list of feature vectors
        self.version = 0
        self.load()

    def load(self):
        with self.lock:
            if os.path.exists(CONFIG_PATH):
                try:
                    with open(CONFIG_PATH, encoding="utf-8") as f:
                        saved = json.load(f)
                    settings = saved.get("settings", {})
                    if saved.get("version", 1) < SETTINGS_VERSION:
                        for k in RETUNED_V2:
                            settings.pop(k, None)
                    self.data["settings"].update(settings)
                    if "profiles" in saved:
                        self.data["profiles"] = saved["profiles"]
                except (OSError, ValueError):
                    pass
            if os.path.exists(GESTURES_PATH):
                try:
                    with open(GESTURES_PATH, encoding="utf-8") as f:
                        self.custom = json.load(f)
                except (OSError, ValueError):
                    self.custom = {}
            self.version += 1

    def save(self):
        with self.lock:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(dict(self.data, version=SETTINGS_VERSION), f, indent=2)
            with open(GESTURES_PATH, "w", encoding="utf-8") as f:
                json.dump(self.custom, f)
            self.version += 1

    @property
    def settings(self):
        return self.data["settings"]

    def all_gestures(self):
        return BUILTIN_GESTURES + SWIPES + sorted(self.custom)

    def mappings_for(self, app):
        """Default profile, overridden gesture-by-gesture by the app's profile."""
        with self.lock:
            merged = {m["gesture"]: m for m in self.data["profiles"].get("default", [])}
            if app and app in self.data["profiles"] and app != "default":
                for m in self.data["profiles"][app]:
                    merged[m["gesture"]] = m
            return merged
