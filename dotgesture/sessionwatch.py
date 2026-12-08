"""Knows when nobody can be using the PC: session locked, display off, or going to sleep.

The camera is turned off then (battery, and the camera light goes out: nothing is watched
while you're away) and back on when you return. Windows tells a window about these events,
so a hidden window on its own thread listens for them. The lock notice alone proved
unreliable (a real lock once never arrived), so the lock state is also read from Windows
once a second (0.07 ms a time).
"""
import ctypes
import threading
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
wtsapi32 = ctypes.WinDLL("wtsapi32")

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_POWERBROADCAST = 0x0218
WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_LOCK, WTS_SESSION_UNLOCK = 7, 8
PBT_APMSUSPEND, PBT_APMRESUMEAUTOMATIC, PBT_POWERSETTINGCHANGE = 0x4, 0x12, 0x8013
NOTIFY_FOR_THIS_SESSION = 0
DEVICE_NOTIFY_WINDOW_HANDLE = 0

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


# GUID_CONSOLE_DISPLAY_STATE {6FE69556-704A-47A0-8F24-C28D936FDA47}: 0 off, 1 on, 2 dimmed
DISPLAY_STATE = GUID(0x6FE69556, 0x704A, 0x47A0, (ctypes.c_ubyte * 8)(0x8F, 0x24, 0xC2, 0x8D, 0x93, 0x6F, 0xDA, 0x47))


class POWERBROADCAST_SETTING(ctypes.Structure):
    _fields_ = [("PowerSetting", GUID), ("DataLength", wintypes.DWORD), ("Data", ctypes.c_ubyte * 1)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterPowerSettingNotification.restype = wintypes.HANDLE
user32.RegisterPowerSettingNotification.argtypes = [wintypes.HANDLE, ctypes.POINTER(GUID), wintypes.DWORD]
user32.UnregisterPowerSettingNotification.argtypes = [wintypes.HANDLE]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DestroyWindow.argtypes = [wintypes.HWND]
wtsapi32.WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wintypes.HWND]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
wtsapi32.WTSRegisterSessionNotification.restype = wintypes.BOOL
wtsapi32.WTSQuerySessionInformationW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                                                 ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
wtsapi32.WTSQuerySessionInformationW.restype = wintypes.BOOL
wtsapi32.WTSFreeMemory.argtypes = [ctypes.c_void_p]
WTS_CURRENT_SESSION, WTSSessionInfoEx = 0xFFFFFFFF, 25


class WTSINFOEX_LEVEL1_W(ctypes.Structure):
    _fields_ = [("SessionId", wintypes.ULONG), ("SessionState", ctypes.c_int), ("SessionFlags", wintypes.LONG)]


def session_locked():
    """True / False from Windows' own lock state, or None if it can't be read.
    (SessionFlags: 0 = locked, 1 = unlocked, on Windows 10 and 11.)"""
    buf, n = ctypes.c_void_p(), wintypes.DWORD()
    if not wtsapi32.WTSQuerySessionInformationW(None, WTS_CURRENT_SESSION, WTSSessionInfoEx,
                                                 ctypes.byref(buf), ctypes.byref(n)):
        return None
    try:
        if n.value < 8 + ctypes.sizeof(WTSINFOEX_LEVEL1_W):
            return None
        flags = ctypes.cast(buf.value + 8, ctypes.POINTER(WTSINFOEX_LEVEL1_W)).contents.SessionFlags
        return {0: True, 1: False}.get(flags)
    finally:
        wtsapi32.WTSFreeMemory(buf)


class SessionWatch:
    """away: True while the session is locked, the display is off, or the PC is going to
    sleep. `changes` counts events (a resume from sleep bumps it too, so the camera can be
    reopened: its connection doesn't survive sleep)."""

    def __init__(self, log=None):
        self.log = log or (lambda m: None)
        self.locked = self.display_off = self.sleeping = False
        self.resumed = 0
        self.hwnd = None
        self._proc = WNDPROC(self._wndproc)     # kept alive: Windows calls it
        self._alive = True
        threading.Thread(target=self._run, daemon=True, name="session-watch").start()
        threading.Thread(target=self._poll, daemon=True, name="session-poll").start()

    def _poll(self):
        import time
        while self._alive:
            st = session_locked()
            if st is not None and st != self.locked:
                self.locked = st
            time.sleep(1.0)

    @property
    def away(self):
        return self.locked or self.display_off or self.sleeping

    def _wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_WTSSESSION_CHANGE:
                if wp == WTS_SESSION_LOCK:
                    self.locked = True
                    self.log("Windows: session locked")
                elif wp == WTS_SESSION_UNLOCK:
                    self.locked = False
                    self.log("Windows: session unlocked")
            elif msg == WM_POWERBROADCAST:
                if wp == PBT_APMSUSPEND:
                    self.sleeping = True
                elif wp == PBT_APMRESUMEAUTOMATIC:
                    self.sleeping = False
                    self.resumed += 1
                elif wp == PBT_POWERSETTINGCHANGE and lp:
                    st = ctypes.cast(lp, ctypes.POINTER(POWERBROADCAST_SETTING)).contents
                    if bytes(st.PowerSetting) == bytes(DISPLAY_STATE):
                        off = st.Data[0] == 0
                        if off != self.display_off:
                            self.log("Windows: display " + ("off" if off else "on"))
                        self.display_off = off
                return 1
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _run(self):
        try:
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW(lpfnWndProc=self._proc, hInstance=hinst, lpszClassName="DotGestureSessionWatch")
            user32.RegisterClassW(ctypes.byref(wc))
            # a plain hidden top-level window: session and power broadcasts don't reach
            # message-only windows
            self.hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "DotGesture session watch", 0,
                                               0, 0, 0, 0, None, None, hinst, None)
            if not self.hwnd:
                raise OSError(ctypes.get_last_error())
            if not wtsapi32.WTSRegisterSessionNotification(self.hwnd, NOTIFY_FOR_THIS_SESSION):
                self.log(f"Lock notices unavailable (error {ctypes.get_last_error()}); checking every second instead")
            note = user32.RegisterPowerSettingNotification(self.hwnd, ctypes.byref(DISPLAY_STATE),
                                                           DEVICE_NOTIFY_WINDOW_HANDLE)
            if not note:
                self.log(f"Screen-off notices unavailable (error {ctypes.get_last_error()})")
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if note:
                user32.UnregisterPowerSettingNotification(note)
        except Exception as e:
            self.log(f"Couldn't watch for screen lock ({e}); the camera stays on while locked")

    def close(self):
        self._alive = False
        if self.hwnd:
            wtsapi32.WTSUnRegisterSessionNotification(self.hwnd)
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
