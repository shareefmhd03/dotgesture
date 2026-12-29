"""DotGesture: runs the gesture engine, serves its window and talks to the DotDeck card.

The window is a local web page (dotgesture/ui) shown in a chromeless Brave app window (Microsoft Edge
where Brave is missing).
A hidden Tk root stays for the always-on-top "paused" badge and a light timer loop that handles
commands from DotDeck and publishes status for it.
"""
import ctypes
import os
import subprocess
import sys
import time
import tkinter as tk
import webbrowser
from ctypes import wintypes

try:  # real pixel coordinates on scaled displays
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import psutil

from . import control, sessionwatch, tray, web
from .config import APP_DIR, RES_DIR, Config
from .engine import Engine

TITLE = "DotGesture"
# (program, its own profile folder), in order of preference
BROWSERS = [(os.path.expandvars(base + rel), os.path.join(APP_DIR, "run", profile))
            for rel, profile in ((r"\BraveSoftware\Brave-Browser\Application\brave.exe", "brave-profile"),
                                 (r"\Microsoft\Edge\Application\msedge.exe", "edge-profile"))
            for base in ("%ProgramFiles%", "%ProgramFiles(x86)%", "%LocalAppData%")]
BROWSER_EXES = {os.path.basename(p).lower() for p, _ in BROWSERS}
BADGE_BG, BADGE_RED, BADGE_FG = "#1A0B0C", "#FF6B72", "#F5F5F7"

user32 = ctypes.windll.user32
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
kernel32 = ctypes.windll.kernel32
HWND_TOPMOST, HWND_NOTOPMOST = wintypes.HWND(-1), wintypes.HWND(-2)
WM_CLOSE, SW_RESTORE, SW_MINIMIZE = 0x0010, 9, 6


def find_window():
    """The DotGesture app window, or None."""
    found = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(hwnd, buf, 64)
        if buf.value != TITLE:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            if psutil.Process(pid.value).name().lower() in BROWSER_EXES:
                found.append(hwnd)
                return False
        except psutil.Error:
            pass
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found[0] if found else None


def bring_forward(hwnd):
    """Put the window in front of everything, even when the click that asked for it
    went to another program (DotDeck's page in the browser)."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    # Windows only lets the app that last got input take the foreground; a tap of Alt
    # counts as that, so the window really comes to the front instead of just flashing.
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    # Borrow the foreground window's input queue for a moment: then Windows treats the
    # request as coming from the program the user is using.
    fg = user32.GetForegroundWindow()
    me = kernel32.GetCurrentThreadId()
    them = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    joined = bool(them and them != me and user32.AttachThreadInput(me, them, True))
    try:
        user32.ShowWindow(hwnd, 5)                      # SW_SHOW
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        # and lift it above other windows even if the focus change is refused
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, 0x0003)    # no move/size
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, 0x0003)  # back to normal stacking
    finally:
        if joined:
            user32.AttachThreadInput(me, them, False)


class App:
    def __init__(self, show=False, announce=False):
        """show: open the window at start (normally it starts in the tray only).
        announce: say where it went (started by hand, not by DotDeck or at sign-in)."""
        self.cfg = Config()
        self.engine = Engine(self.cfg)
        self.root = tk.Tk()
        self.root.title(TITLE + " engine")
        self.root.withdraw()
        self.server = web.Server(self.cfg, self.engine, on_quit=lambda: self.root.after(0, self.close))
        self.browser = None            # Popen of the window, when we started it
        self.tracked = False           # True once we know the window can be watched
        self.window_seen = 0.0         # last time the window was open
        self.window_open = False
        self._was_paused = False
        self._last_cmd = self._last_pub = self._last_win = 0.0
        self._closing = False
        self._raise_until = 0.0
        # Screen locked, display off or asleep: camera off until you're back.
        self.watch = sessionwatch.SessionWatch(self.engine.log)
        self._away_off = False          # we turned the camera off because of that
        self._resumed = 0
        self._build_badge()
        # Lives in the system tray; the window is opened from there (or DotDeck) when wanted.
        self.tray = tray.Tray(os.path.join(RES_DIR, "assets", "app.ico"),
                              lambda: (self.engine.paused, self.engine.running))
        if self.cfg.settings.get("auto_start", True):
            self.engine.start()
        self.engine.log(f"Window address: http://127.0.0.1:{self.server.port}/")
        if show:
            self.open_window()
        elif announce:
            self.tray.notify("DotGesture is running",
                             "It's in the system tray. Click its icon to open the window.")
        self.root.after(100, self.tick)

    # ---- the window ------------------------------------------------------------------
    def open_window(self):
        hwnd = find_window()
        if hwnd:
            bring_forward(hwnd)
            return
        exe, profile = next((b for b in BROWSERS if os.path.isfile(b[0])), (None, None))
        if exe:
            os.makedirs(profile, exist_ok=True)
            state = os.path.join(profile, "Local State")
            if exe.lower().endswith("brave.exe") and not os.path.exists(state):
                with open(state, "w", encoding="utf-8") as f:   # new profile: no usage analytics, no banner about it
                    f.write('{"brave":{"p3a":{"enabled":false,"notice_acknowledged":true},"stats":{"reporting_enabled":false}}}')
            self.browser = subprocess.Popen([
                exe, f"--app={self.server.url}", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--window-size=1260,820",
                "--disable-features=Translate,msEdgeSidebarV2,msEdgeShopping", "--disable-sync",
                "--disable-extensions", "--disable-component-update", "--disable-background-networking",
                # privacy: the window shows the camera, so no crash dumps (they can hold
                # camera frames from memory), no usage reports, pings or safe-browsing lookups
                "--disable-breakpad", "--disable-crash-reporter", "--metrics-recording-only",
                "--no-pings", "--disable-domain-reliability", "--disable-client-side-phishing-detection",
                "--no-service-autorun",
                "--proxy-server=127.0.0.1:9",   # nothing listens there, so it reaches only this PC
                "--renderer-process-limit=1"])
            self.tracked = True
            self.window_seen = time.time()
            self._raise_until = time.time() + 10   # bring it to the front once it appears
        else:  # no Brave or Edge: use the default browser (closing that tab can't be noticed)
            webbrowser.open(self.server.url)
            self.tracked = False

    def close_window(self):
        hwnd = find_window()
        if hwnd:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    def _check_window(self):
        alive = bool(find_window()) or (self.browser is not None and self.browser.poll() is None)
        if alive:
            self.window_seen = time.time()
        self.window_open = alive   # closing the window only hides DotGesture: it stays in the tray

    # ---- pause badge -------------------------------------------------------------------
    def _build_badge(self):
        """Small always-on-top badge so a paused DotGesture never looks frozen."""
        b = tk.Toplevel(self.root, bg=BADGE_BG, highlightthickness=1, highlightbackground="#5A1A1E")
        b.overrideredirect(True)
        b.attributes("-topmost", True)
        b.attributes("-alpha", 0.95)
        tk.Label(b, text="⏸  Gestures paused", bg=BADGE_BG, fg=BADGE_RED, font=("Segoe UI Semibold", 11),
                 padx=16, pady=8).pack(anchor="w")
        tk.Label(b, text="Hold the shaka 🤙 for 1.5 s, or click here to resume", bg=BADGE_BG, fg=BADGE_FG,
                 font=("Segoe UI", 9), padx=16).pack(anchor="w", pady=(0, 10))
        for w in [b] + b.winfo_children():
            w.bind("<Button-1>", lambda e: self.engine.paused and self.engine.toggle_pause())
        b.withdraw()
        self.badge = b

    def _show_badge(self, on):
        if on:
            self.badge.update_idletasks()
            w, h = self.badge.winfo_reqwidth(), self.badge.winfo_reqheight()
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.badge.geometry(f"+{sw - w - 24}+{sh - h - 70}")
            self.badge.deiconify()
        else:
            self.badge.withdraw()

    # ---- DotDeck channel ---------------------------------------------------------------
    def _handle_command(self, word, source="dashboard"):
        e = self.engine
        if word == "dump":   # write the last few seconds of what the camera saw (diagnostics)
            e.dump_trace()
        elif word == "show":
            self.open_window()
        elif word == "hide":
            self.close_window()
        elif word in ("pause", "resume", "toggle_pause"):
            if word == "toggle_pause" or (word == "pause") != e.paused:
                e.toggle_pause()
        elif word == "camera_toggle":
            e.stop() if e.running else e.start()
        elif word == "camera_on" and not e.running:
            e.start()
        elif word == "camera_off" and e.running:
            e.stop()
        elif word == "quit":
            self.close()
            return
        if word and source != "tray":
            e.log(f"Command from dashboard: {word}")

    def _publish(self):
        e, st = self.engine, self.engine.status
        control.write_status({
            "pid": os.getpid(), "time": time.time(), "camera": e.running, "paused": e.paused,
            "gesture": st["gesture"], "hand": st["hand"], "app": st["app"], "fps": round(st["fps"], 1),
            "error": e.error, "window": self.window_open, "port": self.server.port,
            "log_count": e.log_count, "logs": list(e.logs)[-20:], "switch_gesture": st.get("switch_gesture"), "face": st.get("face"), "away": self._away_off,
        })

    def tick(self):
        """Runs every 150 ms for the app's whole life. An error in one round must never stop
        it: once it stopped (a status write failed), the app kept the camera on but no
        longer heard DotDeck, the lock watcher or the tray."""
        if self._closing:
            return
        try:
            self._tick()
        except Exception as e:
            self._tick_errors = getattr(self, "_tick_errors", 0) + 1
            if self._tick_errors <= 3 or self._tick_errors % 100 == 0:
                self.engine.log(f"Background check hit an error ({self._tick_errors}): {e!r}")
        if not self._closing:
            self.root.after(150, self.tick)

    def _tick(self):
        t = time.time()
        while not self.tray.commands.empty():     # chosen from the tray icon
            self._handle_command(self.tray.commands.get_nowait(), source="tray")
            if self._closing:
                return
        if t - self._last_cmd >= 0.25:
            self._last_cmd = t
            word = control.take_command()
            if word:
                self._handle_command(word)
                if self._closing:
                    return
        if self._raise_until and t < self._raise_until:
            hwnd = find_window()          # the window we just opened has appeared
            if hwnd and user32.IsWindowVisible(hwnd):
                self._raise_until = 0.0
                bring_forward(hwnd)
        if t - self._last_win >= 1:
            self._last_win = t
            self._check_window()
            if self._closing:
                return
        if t - self._last_pub >= 1:
            self._last_pub = t
            self._publish()
        self._check_away()
        e = self.engine
        self.tray.set_tip("DotGesture · " + ("camera off" if not e.running else
                                             "paused" if e.paused else "watching"))
        if self.engine.paused != self._was_paused:
            self._was_paused = self.engine.paused
            self._show_badge(self._was_paused)

    def _check_away(self):
        w, e = self.watch, self.engine
        if w.away:
            if e.running and not self._away_off:
                self._away_off = True
                e.log("Screen locked or off: camera off until you're back")
                e.stop()
        elif self._away_off:
            self._away_off = False
            self._resumed = w.resumed
            e.log("You're back: camera on")
            e.start()
        elif w.resumed != self._resumed:
            self._resumed = w.resumed
            if e.running:       # back from sleep without a lock: the old camera link is dead
                e.log("Back from sleep: restarting the camera")
                e.stop()
                e.start()

    def close(self):
        if self._closing:
            return
        self._closing = True
        self.watch.close()
        self.tray.close()
        self.close_window()
        self.engine.stop()
        try:
            self.server.stop()
        except Exception:
            pass
        control.write_status({"pid": os.getpid(), "time": time.time(), "exited": True})
        self.root.destroy()

    def run(self):
        self.root.mainloop()


_mutex = None


def _only_copy(wait_s=8.0):
    """Hold a Windows lock that only one DotGesture can have. Two copies would fight
    over the camera (one gets a black picture). A copy that is still closing gets a few
    seconds to finish before this one gives up."""
    global _mutex
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    deadline = time.time() + wait_s
    while True:
        h = k32.CreateMutexW(None, True, r"Local\DotGesture.single")
        if h and ctypes.get_last_error() != 183:      # 183: it already exists
            _mutex = h                                # held until this process ends
            return True
        if h:
            k32.CloseHandle(ctypes.c_void_p(h))
        st = control.running_instance()
        if time.time() > deadline or (st and not st.get("exited")):
            return False                              # a live copy is running: leave it be
        time.sleep(0.5)


def main():
    # --show: open the window too. --hidden (DotDeck, sign-in): start quietly in the tray.
    show, quiet = "--show" in sys.argv, "--hidden" in sys.argv
    if not _only_copy():  # already running: opening it again shows the window
        if not quiet:
            control.send_command("show")
        return
    App(show=show, announce=not quiet and not show).run()
