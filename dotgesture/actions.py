"""Turns gesture events into keyboard/mouse/app actions on Windows."""
import ctypes
import math
import time
import os
from ctypes import wintypes

import pyautogui

pyautogui.FAILSAFE = False  # the cursor may legitimately touch screen corners
pyautogui.PAUSE = 0

user32 = ctypes.WinDLL("user32", use_last_error=True)

MEDIA_KEYS = ["volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack", "stop"]
HOTKEY_PRESETS = [
    "volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack",
    "alt+left", "alt+right", "ctrl+tab", "ctrl+shift+tab", "ctrl+w", "ctrl+t",
    "ctrl+c", "ctrl+v", "ctrl+z", "alt+tab", "alt+f4", "win+tab", "win+d",
    "win+shift+s", "win+ctrl+left", "win+ctrl+right", "f5", "f11", "space", "esc",
    "left", "right", "up", "down", "pageup", "pagedown", "enter",
]
MOUSE_PRESETS = ["left:click", "left:click_drag", "left:double", "left:drag",
                 "right:click", "middle:click"]


# ---- Unicode typing via SendInput -------------------------------------------------
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def type_text(text):
    inputs = []
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            pyautogui.press("enter")
            continue
        code = ord(ch)
        units = [code] if code <= 0xFFFF else [
            0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)]
        for u in units:
            for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
                inputs.append(INPUT(INPUT_KEYBOARD, _INPUTUNION(ki=KEYBDINPUT(0, u, flags, 0, 0))))
    if inputs:
        arr = (INPUT * len(inputs))(*inputs)
        user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x0001, 0x8000, 0x4000


def set_cursor(x, y):
    """Move the cursor. While a mouse button is held it's sent as real mouse movement
    (SendInput): SetCursorPos only teleports the pointer, which text selection accepts
    but image viewers and other pointer-event apps (WebView2/Chromium, e.g. WhatsApp's
    photo viewer) don't treat as a drag."""
    x, y = int(x), int(y)
    held = (user32.GetAsyncKeyState(0x01) | user32.GetAsyncKeyState(0x02)) & 0x8000
    if held:
        vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
        vw, vh = max(user32.GetSystemMetrics(78), 2), max(user32.GetSystemMetrics(79), 2)
        inp = INPUT(type=0)
        inp.u.mi = MOUSEINPUT(round((x - vx) * 65535 / (vw - 1)), round((y - vy) * 65535 / (vh - 1)), 0,
                              MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, 0)
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        cx, cy = cursor_pos()
        if abs(cx - x) + abs(cy - y) <= 2:
            return
    user32.SetCursorPos(x, y)       # (also where SendInput is refused, e.g. over admin windows)


def move_cursor(x, y):
    set_cursor(x, y)


def cursor_pos():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


class CursorGlide:
    """Moves the real cursor toward a target at ~120 Hz, so it glides smoothly between
    camera frames (the camera only gives 15-30 updates a second). Sleeps when idle."""

    def __init__(self):
        import threading
        from collections import deque
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.active = False
        self.frozen = False
        self.cur = self.target = None
        self.last_set = None
        self.hist = deque(maxlen=90)  # (time, x, y) of recent targets, for click rollback
        self.wheel_pending = 0.0
        self.held = [0.0, 0.0]
        # Even glide: each new target is reached in one camera-frame interval, at a steady
        # speed, so the cursor (and a window or photo being dragged) flows instead of
        # jumping most of the way and then waiting for the next frame.
        self.seg_from = None          # where the cursor was when the current target came
        self.seg_t = 0.0              # when it came
        self.interval = 0.05          # typical time between targets (camera frame time)
        self.sw, self.sh = screen_size()
        threading.Thread(target=self._loop, daemon=True).start()

    def begin(self):
        import time
        with self.lock:
            if not self.active:
                x, y = cursor_pos()
                self.cur = [float(x), float(y)]
                self.seg_from = None
                self.target = [float(x), float(y)]
                self.last_set = (x, y)
                self.hist.clear()
                self.hist.append((time.perf_counter(), float(x), float(y)))
                self.active = True
        self.wake.set()

    def end(self):
        with self.lock:
            self.active = False

    def _clamp(self):
        import time
        self.target[0] = min(max(self.target[0], 0), self.sw - 1)
        self.target[1] = min(max(self.target[1], 0), self.sh - 1)
        now = time.perf_counter()
        gap = now - self.seg_t
        if 0.008 < gap < 0.15:        # (longer gaps: the hand paused, not a frame time)
            self.interval += (min(max(gap, 0.02), 0.1) - self.interval) * 0.2
        if gap > 0.008 or self.seg_from is None:
            self.seg_from, self.seg_t = list(self.cur), now
        self.hist.append((now, self.target[0], self.target[1]))

    def nudge(self, dx, dy):
        with self.lock:
            if self.active and self.frozen:
                self.held[0] += dx      # kept in case a drag starts (see unfreeze)
                self.held[1] += dy
            elif self.active:
                self.target[0] += dx
                self.target[1] += dy
                self._clamp()

    def set_target(self, x, y):
        with self.lock:
            if self.active and not self.frozen:
                self.target = [x, y]
                self._clamp()

    def freeze(self):
        with self.lock:
            self.frozen = True
            self.held = [0.0, 0.0]

    def unfreeze(self, apply=False):
        """apply: also make the movement that happened while frozen (a drag starting:
        the hand moved off the click spot), so the drag follows the hand from the start."""
        with self.lock:
            self.frozen = False
            if apply and self.active and (self.held[0] or self.held[1]):
                self.target[0] += self.held[0]
                self.target[1] += self.held[1]
                self._clamp()
            self.held = [0.0, 0.0]

    def rollback(self, seconds):
        """Jump the cursor back to where it was `seconds` ago and stop there.

        Closing thumb and finger shifts the whole hand a little, so by the time a pinch
        is recognised the cursor has drifted off what you were pointing at. Clicks are
        made at the position from just before the pinch began."""
        import time
        with self.lock:
            if not self.active or not self.hist:
                return
            t = time.perf_counter() - seconds
            pos = self.hist[0]
            for h in self.hist:
                if h[0] <= t:
                    pos = h
                else:
                    break
            self.target = [pos[1], pos[2]]
            self.cur = list(self.target)
            self.seg_from = list(self.cur)
            p = (round(pos[1]), round(pos[2]))
            set_cursor(*p)
            self.last_set = p

    def snap(self, x, y):
        """Put the cursor exactly here (e.g. on the spot of the first click of a double-click)."""
        with self.lock:
            p = (round(x), round(y))
            if self.active:
                self.target = [float(p[0]), float(p[1])]
                self.cur = list(self.target)
                self.seg_from = list(self.cur)
            set_cursor(*p)
            self.last_set = p

    def wheel(self, units):
        """Queue mouse-wheel movement (120 = one notch); sent smoothly at 120 Hz."""
        with self.lock:
            self.wheel_pending += units
        self.wake.set()

    def _send_wheel(self):
        step = self.wheel_pending * 0.3
        if abs(step) < 1:
            step = self.wheel_pending if abs(self.wheel_pending) < 1 else (1 if step > 0 else -1)
        step = int(step)
        if step:
            self.wheel_pending -= step
            send_wheel(step)
        elif abs(self.wheel_pending) < 1:
            self.wheel_pending = 0.0

    def _loop(self):
        import time
        from . import boost
        boost.boost_thread(boost.THREAD_PRIORITY_HIGHEST)  # smooth cursor even when other apps are busy
        while True:
            if not self.active and abs(self.wheel_pending) < 1:
                self.wake.wait()
                self.wake.clear()
                continue
            with self.lock:
                if abs(self.wheel_pending) >= 1:
                    self._send_wheel()
                if self.active:
                    # Someone moved the real mouse: follow it instead of fighting it.
                    real = cursor_pos()
                    if self.last_set and abs(real[0] - self.last_set[0]) + abs(real[1] - self.last_set[1]) > 4:
                        self.cur = [float(real[0]), float(real[1])]
                        self.target = list(self.cur)
                        self.seg_from, self.seg_t = list(self.cur), time.perf_counter()
                    # steady speed from where the cursor was to the target, arriving
                    # just as the next camera frame is due
                    if self.seg_from is None:
                        self.seg_from = list(self.cur)
                    k = min(1.0, (time.perf_counter() - self.seg_t) / self.interval)
                    self.cur[0] = self.seg_from[0] + (self.target[0] - self.seg_from[0]) * k
                    self.cur[1] = self.seg_from[1] + (self.target[1] - self.seg_from[1]) * k
                    pos = (round(self.cur[0]), round(self.cur[1]))
                    if pos != self.last_set:
                        set_cursor(*pos)
                        self.last_set = pos
            time.sleep(1 / 120)


MOUSEEVENTF_WHEEL = 0x0800


def send_wheel(delta):
    inp = INPUT(type=0)
    inp.u.mi = MOUSEINPUT(0, 0, ctypes.c_ulong(delta & 0xFFFFFFFF).value, MOUSEEVENTF_WHEEL, 0, 0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def double_click_time():
    try:
        return user32.GetDoubleClickTime() / 1000
    except Exception:
        return 0.5


def screen_size():
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def foreground_app():
    """(pid, exe name lowercase) of the foreground window."""
    import psutil
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        return pid.value, psutil.Process(pid.value).name().lower()
    except Exception:
        return pid.value, None


class FastMouse:
    """Mouse buttons on gestures, without the usual gesture delay.

    Other gestures wait several steady frames before they count; a click can't afford
    that. A pinch presses the button after `click_frames` frames (default 2) and lets go
    the moment the pinch opens: a real mouse-down / mouse-up, so a quick pinch is a click
    and pinch-move-release is a drag. While pinched the cursor is frozen at the
    rolled-back position until the hand clearly moves or the pinch is held, so a click
    never turns into a tiny accidental drag."""

    def __init__(self, log):
        self.log = log
        self.g = None          # gesture currently holding a button
        self.cand, self.on, self.off = None, 0, 0
        self.lost = 0
        self.down = self.frozen = False
        self.button = self.mode = None
        self.t = 0.0
        self.anchor0 = None
        self.last_click = None   # (time, gesture, x, y, anchor) for double-clicks
        self.last_up = None      # when that click's fingers opened again
        from collections import deque
        self.p_hist = deque(maxlen=20)   # (time, pinch distance)
        self.settle = None       # (until, anchor): cursor held still just after a click

    def release(self, glide, now=None, anchor=None):
        if self.g is None:
            return
        if self.down:
            pyautogui.mouseUp(button=self.button)
            self.log(f"{self.g} → {self.button} click" if self.frozen else f"{self.g} → drop")
        if self.frozen:
            self.last_up = now if now is not None else time.perf_counter()
        else:
            self.last_click = None          # that press became a drag: not half a double-click
        if self.frozen and now is not None:
            # A plain click: opening the fingers jiggles the hand, so keep the cursor where
            # it clicked a moment longer (a second tap then lands on the same spot).
            self.settle = (now + 0.3, anchor)
        else:
            glide.unfreeze()
        self.g, self.down, self.frozen = None, False, False
        self.cand, self.on, self.off = None, 0, 0

    def _closing_since(self, now):
        """When the fingers started closing for this pinch (pinch distance falling frame
        after frame), up to 0.45 s back. Clicks go where the cursor was at that moment:
        closing the fingers nudges the hand, however long it takes."""
        h = self.p_hist
        if len(h) < 2:
            return now
        i, flat = len(h) - 1, 0
        while i > 0 and now - h[i - 1][0] <= 0.45:
            if h[i - 1][1] >= h[i][1] + 0.01:
                flat = 0
            elif flat == 0:
                flat = 1            # one wobbly frame is fine
            else:
                break
            i -= 1
        return h[i][0]

    def update(self, raw, mappings, anchor, now, s, glide, allowed, p_idx=None):
        if p_idx is not None:
            self.p_hist.append((now, p_idx))
        if self.settle and self.g is None:
            until, a0 = self.settle
            moved = anchor and a0 and math.hypot(anchor[0] - a0[0], anchor[1] - a0[1]) > s["drag_start"]
            if now >= until or moved or not allowed:
                self.settle = None
                glide.unfreeze(apply=bool(moved))   # moving on to the next target: keep that
        if self.g is not None:
            if not allowed:
                self.release(glide)
                return
            # A held pinch flickers: the index curls further and the frame reads as a fist,
            # or the hand is missed for a frame or two. While dragging, that's still the
            # pinch as long as the thumb and index fingertip stay together.
            touching = (raw == self.g or (not self.frozen and self.g == "pinch" and raw in (None, "fist")
                                          and (p_idx is None or p_idx < s["pinch_off"] * 1.15)))
            if touching and raw != self.g:
                self.lost = self.lost + 1 if p_idx is None else 0
                touching = self.lost <= 8       # hand gone ~0.4 s: let go
            if touching:
                self.off = 0
                if raw == self.g:
                    self.lost = 0
            else:
                self.off += 1
                # a drag (e.g. selecting text) survives a one-frame dropout; a click lets go at once
                if self.off >= (1 if self.frozen else 2):
                    self.release(glide, now, anchor)
                    return
            if self.frozen and self.down:
                moved = anchor and self.anchor0 and \
                    math.hypot(anchor[0] - self.anchor0[0], anchor[1] - self.anchor0[1]) > s["drag_start"]
                if moved or now - self.t >= s["drag_hold_ms"] / 1000:
                    glide.unfreeze(apply=moved)
                    self.frozen = False
                    self.log(f"{self.g} → drag")
            return
        m = mappings.get(raw) if (raw and allowed) else None
        if not m or m.get("action") != "mouse":
            self.cand, self.on = None, 0
            return
        if raw == self.cand:
            self.on += 1
        else:
            self.cand, self.on = raw, 1
        lc = self.last_click
        # A double-tap with the fingers is slower than a double-click with a mouse button:
        # count the second tap from when the first one let go, with our own (longer) window.
        # (left button only: a right double-click is never wanted and touching the face
        # once produced one)
        second = (lc is not None and lc[1] == raw and self.last_up is not None
                  and _parse_mouse(m.get("value"))[0] == "left"
                  and now - self.last_up < s.get("double_tap_ms", 700) / 1000)
        needed = s.get("click_frames", 2)
        if second:
            needed = 1                      # second tap of a double-click: no waiting
        elif raw == "pinch_middle":
            needed += 2                     # right-click opens menus: be sure first
        if self.on < needed:
            return
        self.button, self.mode = _parse_mouse(m.get("value"))
        cx, cy = cursor_pos()
        # Windows only pairs two clicks within a couple of pixels; tapping twice always
        # nudges the hand, so a second tap near the first goes exactly onto its spot.
        if second and math.hypot(cx - lc[2], cy - lc[3]) < 45:
            glide.snap(lc[2], lc[3])
        else:
            second = False
            began = self._closing_since(now)
            back = max(s.get("click_rollback_ms", 150) / 1000, time.perf_counter() - began + 0.02)
            glide.rollback(min(back, 0.5))
        self.settle = None
        glide.freeze()
        x, y = cursor_pos()
        if second and self.mode != "double" and now - lc[0] > double_click_time() - 0.03:
            # Too slow for Windows to pair with the first click: click once more right
            # here, so this press arrives straight after a click and counts as the double.
            pyautogui.click(button=self.button)
        self.last_click = None if second else (now, raw, x, y, anchor)   # a third tap starts over
        self.last_up = None
        self.g, self.t, self.anchor0, self.off = raw, now, anchor, 0
        self.lost = 0
        self.frozen = True
        if self.mode in ("click", "double"):
            (pyautogui.doubleClick if self.mode == "double" else pyautogui.click)(button=self.button)
            self.log(f"{raw} → {self.button} {'double' if second else self.mode}")
            self.down = False
        else:  # drag / click_drag: real press now, release when the pinch opens
            pyautogui.mouseDown(button=self.button)
            self.down = True
            if second:
                self.log(f"{raw} → {self.button} double-click")


_glide = None


def get_glide():
    """One glide thread for the whole app, reused across camera restarts."""
    global _glide
    if _glide is None:
        _glide = CursorGlide()
    return _glide


def _keys(value):
    return [k.strip().lower() for k in value.split("+") if k.strip()]


def _parse_mouse(value):
    button, _, mode = (value or "left:click").partition(":")
    return (button or "left"), (mode or "click")


class Dispatcher:
    """Runs one mapping per active gesture through tap / hold / repeat / continuous lifecycles."""

    def __init__(self, cfg, log, on_pause):
        import queue
        import threading
        self.cfg = cfg
        self.log = log
        self.on_pause = on_pause
        self.active = None  # dict describing the running gesture
        # Key presses, typing and launching apps run on a worker thread, so a slow
        # action (an app taking a while to open) never stalls the camera loop.
        self.q = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        while True:
            m = self.q.get()
            try:
                self._do(m)
            finally:
                self.q.task_done()

    def flush(self):
        """Wait until queued actions have run (used by tests)."""
        self.q.join()

    # one-shot actions --------------------------------------------------------------
    def run_once(self, m):
        if m.get("action") == "pause":
            self._do(m)  # instant, and must not wait behind other actions
            return
        if self.q.qsize() >= 3:
            return  # a burst of gestures: drop extras rather than replay them late
        self.q.put(m)

    def _do(self, m):
        a, v = m.get("action"), m.get("value", "")
        try:
            if a == "hotkey" and v:
                keys = _keys(v)
                pyautogui.hotkey(*keys) if len(keys) > 1 else pyautogui.press(keys[0])
            elif a == "mouse":
                button, mode = _parse_mouse(v)
                if mode == "double":
                    pyautogui.doubleClick(button=button)
                else:
                    pyautogui.click(button=button)
            elif a == "type" and v:
                type_text(v)
            elif a == "launch" and v:
                from . import winfocus
                if winfocus.focus_existing(v):   # already open: switch to it, don't open another
                    self.log(f"{m['gesture']} → switched to {m.get('label') or v}")
                    return
                os.startfile(v)
            elif a == "pause":
                self.on_pause()
            else:
                return
            self.log(f"{m['gesture']} → {a} {v}".rstrip())
        except Exception as e:  # never let a bad mapping kill the camera loop
            self.log(f"{m['gesture']}: failed ({e})")

    def _continuous(self, m):
        a = m.get("action")
        if a in ("scroll", "key_hold", "app_switch"):
            return True
        if a == "mouse":
            return _parse_mouse(m.get("value"))[1] in ("drag", "click_drag")
        return False

    # lifecycle ---------------------------------------------------------------------
    def start(self, m, t, anchor):
        self.end(t)
        s = self.cfg.settings
        st = {"m": m, "t0": t, "fired": False, "down": False,
              "anchor": anchor, "acc": 0.0, "last": t,
              "next": t + max(0.4, s["repeat_ms"] / 1000)}
        self.active = st
        a = m.get("action")
        if a == "key_hold":
            for k in _keys(m.get("value", "")):
                pyautogui.keyDown(k)
            st["down"] = True
            self.log(f"{m['gesture']} → holding {m.get('value')}")
        elif a == "mouse" and _parse_mouse(m.get("value"))[1] == "drag":
            pyautogui.mouseDown(button=_parse_mouse(m.get("value"))[0])
            st["down"] = True
        elif a == "scroll":
            self.log(f"{m['gesture']} → scroll mode")
        elif not self._continuous(m) and m.get("trigger", "tap") == "repeat":
            # Repeating actions (volume) wait for the pose to be held a moment: a hand
            # lifting into view passes through thumb-up shapes for a frame or two.
            st["next"] = t + self.REPEAT_FIRST
        elif not self._continuous(m) and m.get("trigger", "tap") == "tap":
            st["fired"] = True
            self.run_once(m)

    def update(self, t, anchor):
        st = self.active
        if not st:
            return
        m, s = st["m"], self.cfg.settings
        a, trig = m.get("action"), m.get("trigger", "tap")
        held = t - st["t0"]
        if a == "scroll" and anchor and st["anchor"]:
            self._scroll(st, t, anchor, s)
        elif a == "mouse" and _parse_mouse(m.get("value"))[1] == "click_drag":
            if not st["down"] and held * 1000 >= s["drag_hold_ms"]:
                pyautogui.mouseDown(button=_parse_mouse(m.get("value"))[0])
                st["down"] = True
                self.log(f"{m['gesture']} → drag")
        elif not self._continuous(m):
            if trig == "hold" and not st["fired"] and held * 1000 >= m.get("hold_ms", s["hold_ms"]):
                st["fired"] = True
                self.run_once(m)
            elif trig == "repeat" and t >= st["next"]:
                st["next"] = t + s["repeat_ms"] / 1000
                self.run_once(m)
        st["last"] = t

    REPEAT_FIRST = 0.8      # s a repeating gesture must be held before its first step
    SCROLL_REST_R = 0.008   # hand moves smaller than this (frame heights) don't scroll
    SCROLL_EDGE = 0.15      # this far from where scrolling began: keep scrolling
    SCROLL_DELAY = 0.15     # s scroll output is held back (see hold_scroll)

    def _scroll(self, st, t, anchor, s):
        """Hand up/down scrolls like two fingers on a touchpad: the page follows the hand
        (hand up = scroll up), faster moves go further. Holding the hand well above or below
        where you started keeps scrolling, for long pages."""
        y, dt = anchor[1], max(t - st["last"], 1e-3)
        prev = st.get("prev", y)
        st["prev"] = y
        units = 0.0
        if not st.get("moving"):
            rest = st.setdefault("rest", y)
            if abs(y - rest) > self.SCROLL_REST_R:
                st["moving"], st["hold"], st["hold_t"] = True, y, t
                prev = rest + (self.SCROLL_REST_R if y > rest else -self.SCROLL_REST_R)
        elif abs(y - st["hold"]) > self.SCROLL_REST_R:
            st["hold"], st["hold_t"] = y, t
        elif t - st["hold_t"] > 0.25:
            st["moving"], st["rest"] = False, st["hold"]
        if st.get("moving"):
            d = prev - y
            v = abs(d) / dt
            units += d * s["scroll_speed"] * 400 * (1 + min(v / 0.5, 2.0))
        off = st["anchor"][1] - y
        if abs(off) > self.SCROLL_EDGE:
            units += (1 if off > 0 else -1) * s["scroll_speed"] * 120 * dt * min((abs(off) - self.SCROLL_EDGE) / 0.1, 2.0)
        q = st.setdefault("queue", [])
        if units:
            q.append((t, units))
        # Sent a moment late, so the motion of a hand leaving the pose (to rest) can be
        # thrown away before it scrolls (see hold_scroll).
        while q and t - q[0][0] >= self.SCROLL_DELAY:
            get_glide().wheel(q.pop(0)[1])

    def hold_scroll(self):
        """The scroll pose just broke (hand leaving, e.g. going down to rest): drop the
        movement not yet sent and start afresh if the pose comes back."""
        st = self.active
        if st and st["m"].get("action") == "scroll":
            st["queue"] = []
            st.pop("prev", None)
            st.pop("rest", None)
            st["moving"] = False

    def end(self, t=None):
        st, self.active = self.active, None
        if not st:
            return
        m = st["m"]
        a = m.get("action")
        if a == "key_hold" and st["down"]:
            for k in reversed(_keys(m.get("value", ""))):
                pyautogui.keyUp(k)
        elif a == "mouse":
            button, mode = _parse_mouse(m.get("value"))
            if st["down"]:
                pyautogui.mouseUp(button=button)
                self.log(f"{m['gesture']} → drop")
            elif mode == "click_drag":
                pyautogui.click(button=button)
                self.log(f"{m['gesture']} → {button} click")


class DesktopSlide:
    """Four fingers up (thumb tucked), like a four-finger swipe on a touchpad:
    - slide sideways: move between virtual desktops (Win+Ctrl+Left/Right); the desktops
      follow the hand, so sliding left brings in the desktop on the right. Every STEP of
      travel is one desktop, so a long slide crosses several.
    - swipe up: Task View, all open windows (Win+Tab); swipe down: show the desktop
      (Win+D). Once per pose: lower the hand or change shape to do it again."""

    START_FRAMES = 2     # frames of "four" before the slide is armed
    STEP = 0.11          # frame widths of sideways travel per desktop
    GAP_S = 0.25         # min time between two desktop changes
    LOST_S = 0.3         # pose misread / hand missed this long: slide over
    MOVE_MIN = 0.03      # frame widths: past this the hand is sliding, not resting
    V_STEP = 0.12        # frame heights of up/down travel for Task View / show desktop
    CALM_STEP = 0.015    # frame widths per frame: slower than this the hand is "still"
    JUMP = 0.08          # one frame moving further than this is a re-detection, not a slide
    RISE = 0.22          # frame heights: a quick rise this big is a swipe up, even from below
    RISE_S = 0.6         # ... within this long
    DOWN_WAIT_S = 0.25   # a swipe down must stay in view this long (lowering to rest leaves)
    REST_Y = 0.88        # below this (picture height) the hand is leaving at the bottom

    def __init__(self, log):
        self.log = log
        self.on = 0
        self.x0 = self.y0 = None
        self.vdone = False     # up/down already used in this pose
        self.prev = None       # last anchor, to tell a still hand from a moving one
        self.seen = 0.0
        self.last = -10.0
        self.moved = False
        self.used = False      # changed desktop in this pose: no app switcher until it ends
        self.gap = False       # hand missed since the last four/open frame
        from collections import deque
        self.track = deque(maxlen=30)   # (time, x, y) of this four-finger pose
        self.down_t = None     # swipe down seen, waiting to see the hand stay

    def update(self, now, raw, current, anchor, allowed):
        if self.used and (anchor is None or current not in ("four", "open_palm")) and raw not in ("four", "open_palm"):
            self.used = False
        pose = raw in ("four", "open_palm") and anchor is not None
        # The rise is tracked even before the hand counts as settled: raising four fingers
        # from below the picture is itself the swipe up.
        if pose:
            if self.track and (now - self.track[-1][0] > self.LOST_S or math.hypot(
                    anchor[0] - self.track[-1][1], anchor[1] - self.track[-1][2]) > 2 * self.JUMP):  # a fast swipe moves ~0.08 a frame
                self.track.clear()
            self.track.append((now, anchor[0], anchor[1]))
        elif now - (self.track[-1][0] if self.track else 0) > self.LOST_S:
            self.track.clear()
        if self.down_t is not None:
            # Lowering the hand to rest looks like a swipe down. A real one ends with the
            # four fingers still in view; going to rest, the hand leaves or curls.
            if not allowed or not pose or anchor[1] > self.REST_Y:
                self.down_t = None
                self.log("Four fingers down ignored: hand lowered to rest")
            elif now - self.down_t >= self.DOWN_WAIT_S:
                self.down_t = None
                pyautogui.hotkey("win", "d")
                self.last, self.used = now, True
                self.log("Four fingers down → show desktop")
            return
        if not allowed:
            self.on, self.x0, self.moved, self.vdone = 0, None, False, False
            return
        # The tucked thumb is hard to see, especially while the hand moves: a four-finger
        # slide reads four / open / four / open. So once "four" has been seen a couple of
        # times, an open hand counts as the same pose until the hand changes shape.
        if anchor is None:
            self.gap = True
        if raw in ("four", "open_palm") and anchor is not None:
            self.seen = now
            # Lost and found again, or found far away in one frame: the tracker picked the
            # hand up somewhere new (or a sweeping arm). That jump isn't a slide, so start
            # over from a still moment.
            if self.x0 is not None and (self.gap or (self.prev is not None and math.hypot(
                    anchor[0] - self.prev[0], anchor[1] - self.prev[1]) > self.JUMP)):
                self.x0 = None
            self.gap = False
            if raw == "four":
                self.on += 1
            if self.x0 is None and self.on >= self.START_FRAMES:
                # start from a moment the hand is still, so raising the hand into view
                # or bringing it over from elsewhere isn't a swipe
                calm = self.prev is not None and math.hypot(anchor[0] - self.prev[0],
                                                            anchor[1] - self.prev[1]) < self.CALM_STEP
                if calm:
                    self.x0, self.y0 = anchor[0], anchor[1]
            self.prev = anchor
        elif now - self.seen > self.LOST_S:
            self.on, self.x0, self.moved, self.vdone, self.prev = 0, None, False, False, None
            return
        if pose and not self.vdone and self.on >= self.START_FRAMES and now - self.last >= self.GAP_S:
            low = max((p for p in self.track if now - p[0] <= self.RISE_S), key=lambda p: p[2])
            rise = low[2] - anchor[1]
            if rise >= self.RISE and rise > 1.5 * abs(anchor[0] - low[1]):
                pyautogui.hotkey("win", "tab")
                self.vdone, self.last, self.used = True, now, True
                self.log("Four fingers up → all windows (Task View)")
                return
        if self.x0 is None or anchor is None:
            return
        d = anchor[0] - self.x0
        dy = anchor[1] - self.y0
        if abs(d) > self.MOVE_MIN or abs(dy) > self.MOVE_MIN:
            self.moved = True
        # up / down: mostly vertical travel (y grows downward in the picture)
        if not self.vdone and abs(dy) >= self.V_STEP and abs(dy) > 1.5 * abs(d) and now - self.last >= self.GAP_S:
            self.vdone = True
            if dy < 0:
                pyautogui.hotkey("win", "tab")
                self.last, self.used = now, True
                self.log("Four fingers up → all windows (Task View)")
            else:
                self.down_t = now      # confirmed (or dropped) over the next frames
            return
        if self.vdone:
            return          # finishing an up/down swipe: no sideways desktop change
        if abs(d) >= self.STEP and abs(d) > abs(dy) and now - self.last >= self.GAP_S:
            # mirrored view: d > 0 is the hand moving to the user's right
            key = "left" if d > 0 else "right"
            pyautogui.hotkey("win", "ctrl", key)
            self.x0 += self.STEP if d > 0 else -self.STEP
            self.last, self.used = now, True
            self.log(f"Four fingers → desktop {'left' if key == 'left' else 'right'}")

    @property
    def busy(self):
        """Sliding (or just slid): the app switcher and swipes keep out of the way."""
        return self.moved or self.used


class AppSwitcher:
    """Pick an app with the hand, like Alt+Tab.

    Hold the switch gesture (an open hand) still for a moment: the switcher shows every
    open app. Slide the hand left or right to move the highlight, close it into a fist to
    switch to the highlighted app. Taking the hand out of view cancels."""

    HOLD_S = 0.5       # the gesture held this long opens the switcher (a quick swipe doesn't)
    STEP = 0.06        # frame widths of sideways hand movement per app
    FIST_FRAMES = 2    # frames of fist that pick the app
    LOST_S = 0.6       # hand out of view this long: cancel
    STILL_R = 0.05     # frame widths: staying within this of where the hold began is "still"

    def __init__(self, log):
        self.log = log
        self.open = False
        self.suppress = None    # the fist that picked an app must not also run its own action
        self.x0 = self.steps = self.fist = 0
        self.seen = 0.0
        self.hold = None        # (time, x, y) where the still open hand began
        self.gesture = None     # the pose that opened it

    def update(self, now, gesture, current, since, raw, anchor, allowed):
        """gesture: the pose that opens it (None = feature off); current/since: the steady
        pose and when it began; raw: this frame's pose; anchor: palm position or None."""
        if self.suppress and raw != self.suppress and current != self.suppress:
            self.suppress = None
        if not self.open:
            # It opens on an open hand held roughly still; one that travels (a swipe)
            # starts the count again. A relaxed open hand often reads with the thumb
            # tucked ("four"), so that counts as open too.
            poses = (gesture, "four") if gesture == "open_palm" else (gesture,)
            if anchor is None or current not in poses or raw not in poses + (None,):
                if anchor is None or current not in poses:
                    self.hold = None
                return
            if self.hold is None or math.hypot(anchor[0] - self.hold[1], anchor[1] - self.hold[2]) > self.STILL_R:
                self.hold = (now, anchor[0], anchor[1])
            if allowed and gesture and now - self.hold[0] >= self.HOLD_S:
                pyautogui.keyDown("alt")
                pyautogui.press("tab")
                self.open, self.x0, self.steps, self.fist, self.seen = True, anchor[0], 0, 0, now
                self.gesture = gesture
                self.hold = None
                self.log("App switcher: slide left/right, make a fist to pick")
            return
        if not allowed:
            self.close()
            return
        if anchor is None:
            if now - self.seen > self.LOST_S:
                self.close()
            return
        self.seen = now
        if raw == "fist":
            self.fist += 1
            if self.fist >= self.FIST_FRAMES:
                pyautogui.keyUp("alt")
                self.open, self.suppress = False, "fist"
                self.log("App switcher: switched")
            return
        self.fist = 0
        if raw not in (gesture, "four", "open_palm", None):
            return          # hand on its way to a fist (half-closed shapes): don't move
        # mirrored camera view: hand to the right = highlight moves right
        want = int((anchor[0] - self.x0) / self.STEP)
        while self.steps < want:
            pyautogui.press("tab"); self.steps += 1
        while self.steps > want:
            pyautogui.hotkey("shift", "tab"); self.steps -= 1

    def close(self):
        """Cancel: leave the app you were in."""
        if self.open:
            pyautogui.press("esc")
            pyautogui.keyUp("alt")
            self.open = False
            self.log("App switcher: cancelled")


HTCAPTION = 2
WM_NCHITTEST = 0x0084


def title_bar_at(x, y):
    """True when screen point (x, y) is on a window's title bar (where a mouse drag moves it)."""
    try:
        hwnd = user32.WindowFromPoint(wintypes.POINT(x, y))
        if not hwnd:
            return False
        root = user32.GetAncestor(hwnd, 2) or hwnd           # GA_ROOT
        res = ctypes.c_size_t(0)
        lp = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        ok = user32.SendMessageTimeoutW(root, WM_NCHITTEST, 0, lp, 0x0002, 60, ctypes.byref(res))
        return bool(ok) and res.value == HTCAPTION
    except Exception:
        return False


class WindowGrab:
    """Grab a window by its title bar with the whole hand.

    Point at the title bar, close the hand into a fist: the left button goes down there.
    The fist then carries the window (the cursor follows the knuckles), and opening the
    hand drops it. A fist anywhere else is left alone (it's play/pause)."""

    FIST_FRAMES = 2      # frames of fist that grab
    OPEN_FRAMES = 3      # frames of a non-fist pose that drop (a fist flickers now and then)
    LOST_S = 0.4         # hand out of view this long: drop
    POINT_RECENT = 0.8   # s: the fist must come right after pointing at the title bar

    def __init__(self, log):
        self.log = log
        self.active = False
        self.fist = self.other = 0
        self.seen = 0.0
        self.ended = -10.0
        self.suppress = None    # the grabbing fist must not also play/pause

    def update(self, now, raw, hand, cursor_t, allowed, over_title):
        """over_title: callable, checked only when a grab could start."""
        if self.suppress and raw != self.suppress:
            self.suppress = None
        if not self.active:
            self.fist = self.fist + 1 if raw == "fist" else 0
            if (allowed and self.fist >= self.FIST_FRAMES
                    and now - cursor_t < self.POINT_RECENT and over_title()):
                pyautogui.mouseDown(button="left")
                self.active, self.other, self.seen, self.suppress = True, 0, now, "fist"
                self.log("fist → grabbed window (open your hand to drop)")
            return
        if not allowed:
            self.drop(now)
            return
        if not hand:
            if now - self.seen > self.LOST_S:
                self.drop(now)
            return
        self.seen = now
        self.other = 0 if raw == "fist" else self.other + 1
        if self.other >= self.OPEN_FRAMES:
            self.drop(now)

    def drop(self, now=None):
        if self.active:
            pyautogui.mouseUp(button="left")
            self.active, self.fist = False, 0
            self.ended = now if now is not None else self.ended
            self.log("open hand → dropped window")


class TwoHands:
    """Gestures made with both hands.

    - Both hands pinch, then move apart / together: zoom in / out (Ctrl + mouse wheel, which
      zooms photos, web pages and documents around the cursor).
    - Both hands make an L (like framing a photo) and hold it: Win+Shift+S, the snipping
      tool, to pick the part of the screen to capture.
    While the second hand is in one of these poses the main hand's clicks and cursor are
    held off, so starting a zoom doesn't click or move things."""

    ZOOM_FRAMES = 2       # frames with both hands pinched before zooming starts
    ZOOM_STEP = 0.07      # change in log(distance between hands) per zoom notch
    ZOOM_NOISE = 0.004    # smaller per-frame changes are hand shake
    END_FRAMES = 3        # frames without the two-hand pinch that end the zoom
    SHOT_HOLD = 0.4       # s both L's must be held
    SHOT_GRACE = 0.3      # s a misread (one hand briefly not read as L) may last
    SHOT_GAP = 2.0        # s before another screenshot can be taken
    SNIP_S = 8.0          # s after a screenshot with no two-hand zoom (picking the area)

    def __init__(self, log):
        self.log = log
        self.zooming = False
        self.both = self.off = 0
        self.ref = None
        self.acc = 0.0
        self.notches = 0
        self.l_since = None
        self.l_last = -10.0
        self.shot_ready = True
        self.last_shot = -10.0
        self.busy = False

    def update(self, now, raw1, raw2, p1, p2, allowed=True, d1=None, d2=None, pinch_off=0.44):
        """raw1/raw2: main / second hand pose (raw2 None when there's no second hand);
        p1/p2: the two pinch points (thumb-index midpoints) in frame coordinates;
        d1/d2: each hand's thumb-index distance (None when that hand isn't seen)."""
        # (no zoom while snipping: dragging out the area must not turn into Ctrl+wheel)
        pinching = (allowed and raw1 == "pinch" and raw2 == "pinch" and p1 and p2
                    and now - self.last_shot >= self.SNIP_S)
        # ---- zoom
        if not self.zooming:
            self.both = self.both + 1 if pinching else 0
            if self.both >= self.ZOOM_FRAMES:
                pyautogui.keyDown("ctrl")
                self.zooming, self.off, self.acc, self.notches = True, 0, 0.0, 0
                self.ref = math.hypot(p1[0] - p2[0], p1[1] - p2[1])
                self.log("Two-hand pinch: move hands apart to zoom in, together to zoom out")
        else:
            # Once zooming, a hand whose pinch reads as a fist for a frame (fingers curling)
            # still counts: what matters is that thumb and index stay together.
            held = (allowed and p1 and p2 and d1 is not None and d2 is not None
                    and d1 < pinch_off * 1.15 and d2 < pinch_off * 1.15)
            if pinching or held:
                self.off = 0
                d = math.hypot(p1[0] - p2[0], p1[1] - p2[1])
                if self.ref and d > 1e-3:
                    delta = math.log(d / self.ref)
                    self.ref = d
                    if abs(delta) >= self.ZOOM_NOISE:
                        self.acc += delta
                while self.acc >= self.ZOOM_STEP:
                    send_wheel(120); self.acc -= self.ZOOM_STEP; self.notches += 1
                while self.acc <= -self.ZOOM_STEP:
                    send_wheel(-120); self.acc += self.ZOOM_STEP; self.notches -= 1
            else:
                self.off += 1
                if self.off >= self.END_FRAMES or not allowed:
                    self.stop()
        # ---- screenshot
        # Both hands in an L. Moving fingers flicker (an L reads as "point" for a frame, or
        # the second hand is missed), so short gaps don't restart the count.
        both_l = allowed and raw1 == "L" and raw2 == "L"
        if both_l:
            self.l_last = now
            if self.l_since is None:
                self.l_since = now
        elif now - self.l_last > self.SHOT_GRACE:
            self.l_since = None
            self.shot_ready = True            # hands left the pose: may shoot again
        if (both_l and self.l_since is not None and self.shot_ready
                and now - self.l_since >= self.SHOT_HOLD and now - self.last_shot >= self.SHOT_GAP):
            pyautogui.hotkey("win", "shift", "s")
            self.shot_ready, self.last_shot = False, now
            self.log("Two-hand L → screenshot (Win+Shift+S)")
        # Held off for the main hand only while a two-hand gesture is on its way: zooming,
        # both hands pinched, or an L hold that hasn't fired yet. Once the screenshot is
        # taken the main hand is free at once (it has to drag out the snip), even if the
        # second hand is still up in an L.
        self.busy = (self.zooming or self.both > 0
                     or (self.shot_ready and (raw2 == "L" or now - self.l_last <= self.SHOT_GRACE)))

    def recent_shot(self, now):
        """True for a while after a screenshot: the user is picking the area to snip."""
        return now - self.last_shot < self.SNIP_S

    def stop(self):
        if self.zooming:
            pyautogui.keyUp("ctrl")
            self.zooming = False
            self.log(f"Zoom done ({'+' if self.notches >= 0 else ''}{self.notches} steps)")
