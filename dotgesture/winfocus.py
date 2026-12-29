"""Bring an already-open app to the front instead of starting it again.

"Open Brave" should switch to the Brave window you already have, not open a new one.
A launch target is matched to open windows by its program file (desktop apps), or by
its app ID (Store apps such as WhatsApp). Each further press, while that app is already
in front, steps to its next window. If nothing matches, the caller launches it as before.
"""
import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x80
GW_OWNER = 4
SW_RESTORE = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DWMWA_CLOAKED = 14

user32.GetWindowLongW.restype = ctypes.c_long
user32.GetWindow.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
kernel32.OpenProcess.restype = wintypes.HANDLE

_cache = {}
_lock = threading.Lock()
# Apps that open as windows of another program (browser web apps): launch them as before.
_PROXIES = {"chrome_proxy.exe", "msedge_proxy.exe"}
# App windows drawn by the browser: "Open Brave" must not switch to these. A normal browser
# window never matches, because its title ends with the browser's name.
_APP_TITLES = {"DotGesture", "DotCare", "DotDeck"}


def _resolve(target):
    """('exe', path) or ('aumid', id) for a launch target, or None when it isn't an app."""
    with _lock:
        if target in _cache:
            return _cache[target]
    t = target.strip().strip('"')
    found = None
    low = t.lower()
    if low.startswith("shell:appsfolder\\"):
        app_id = t.split("\\", 1)[1]
        if "!" in app_id:                       # Store app: Package!App
            found = ("aumid", app_id)
        else:                                   # desktop app: ask the shell for its program
            try:
                ps = ("$i=(New-Object -ComObject Shell.Application).NameSpace('shell:AppsFolder')"
                      ".Items()|?{$_.Path -eq $env:DG_APPID}|select -First 1;"
                      "if($i){$i.ExtendedProperty('System.Link.TargetParsingPath')}")
                r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                   capture_output=True, text=True, timeout=15,
                                   env=dict(os.environ, DG_APPID=app_id),
                                   creationflags=0x08000000)   # no console window
                exe = r.stdout.strip()
                if exe.lower().endswith(".exe"):
                    found = ("exe", exe)
            except Exception:
                found = None
    elif low.endswith(".exe") and os.path.isfile(t):
        found = ("exe", t)
    if found and found[0] == "exe" and os.path.basename(found[1]).lower() in _PROXIES:
        found = None
    with _lock:
        _cache[target] = found
    return found


def _process_info(pid):
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None, None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        exe = buf.value if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else None
        aumid = None
        try:
            n2 = ctypes.c_uint32(512)
            buf2 = ctypes.create_unicode_buffer(512)
            if kernel32.GetApplicationUserModelId(h, ctypes.byref(n2), buf2) == 0:
                aumid = buf2.value
        except AttributeError:
            pass
        return exe, aumid
    finally:
        kernel32.CloseHandle(h)


def _cloaked(hwnd):
    try:
        v = ctypes.c_int(0)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), 4)
        return v.value != 0
    except Exception:
        return False


def app_windows():
    """Windows that would show in Alt+Tab, front-most first: (hwnd, exe, aumid)."""
    out, infos = [], {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if (user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0
                and not user32.GetWindow(hwnd, GW_OWNER)
                and not user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW
                and not _cloaked(hwnd)):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in infos:
                infos[pid.value] = _process_info(pid.value)
            exe, aumid = infos[pid.value]
            out.append((hwnd, exe, aumid))
        return True

    user32.EnumWindows(cb, 0)
    return out


def _title(hwnd):
    buf = ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(wintypes.HWND(hwnd), buf, 64)
    return buf.value


def _bring_forward(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    # Windows only lets the app that last had input change the front window; a quick
    # Alt tap counts as that input (the same trick the Alt+Tab switcher relies on).
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)


def focus_existing(target):
    """Bring the target app's open window to the front. Returns True if one was found."""
    kind = _resolve(target)
    if not kind:
        return False
    k, val = kind
    val_l = val.lower()
    wins = [w for w in app_windows()
            if (k == "exe" and w[1] and w[1].lower() == val_l)
            or (k == "aumid" and w[2] and w[2].lower() == val_l)]
    wins = [w for w in wins if _title(w[0]) not in _APP_TITLES]
    if not wins:
        return False
    fg = user32.GetForegroundWindow()
    # Already in front: step to its next window (front-most order, so take the last one).
    pick = wins[-1] if (fg in [w[0] for w in wins] and len(wins) > 1) else wins[0]
    if pick[0] == fg and len(wins) == 1 and not user32.IsIconic(pick[0]):
        return True
    _bring_forward(pick[0])
    time.sleep(0.05)
    return True
