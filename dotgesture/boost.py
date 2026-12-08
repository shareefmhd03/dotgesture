"""Keep DotGesture fast while another app is in front.

Windows 11 treats programs whose window isn't in front as background work:
- "Efficiency mode" (EcoQoS) moves them to slow, power-saving CPU cores at low clock speed,
  so hand tracking takes several times longer per frame.
- Their timer requests are coarsened, so a 1/120 s sleep becomes 15+ ms and the cursor
  glide stutters.
- At normal priority, a busy browser or video player can delay their threads.

DotGesture controls the foreground app, so it is almost always the background one. These
calls opt it out of all three, only while the camera is running.
"""
import ctypes
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
winmm = ctypes.WinDLL("winmm")

PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION = 0x4
ProcessPowerThrottling = 4
ABOVE_NORMAL_PRIORITY_CLASS = 0x8000
NORMAL_PRIORITY_CLASS = 0x20
THREAD_PRIORITY_ABOVE_NORMAL = 1
THREAD_PRIORITY_HIGHEST = 2


class _PPT(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.GetCurrentThread.restype = wintypes.HANDLE
kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel32.SetProcessInformation.restype = wintypes.BOOL
kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]


def _set_throttling(opt_out):
    # ControlMask says which policies we decide; StateMask 0 = "don't throttle".
    mask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED | PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION
    s = _PPT(PROCESS_POWER_THROTTLING_CURRENT_VERSION, mask if opt_out else 0, 0)
    return bool(kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), ProcessPowerThrottling,
                                               ctypes.byref(s), ctypes.sizeof(s)))


_on = False


def full_speed(on=True):
    """Process-wide: no efficiency mode, precise timers, above-normal priority. Returns a note.
    Turned off again while nobody is in front of the camera, so Windows can save power."""
    global _on
    if on == _on:
        return "unchanged"
    _on = on
    ok_eco = _set_throttling(on)
    ok_pri = bool(kernel32.SetPriorityClass(kernel32.GetCurrentProcess(),
                                            ABOVE_NORMAL_PRIORITY_CLASS if on else NORMAL_PRIORITY_CLASS))
    if on:
        winmm.timeBeginPeriod(1)
    else:
        winmm.timeEndPeriod(1)
    return f"efficiency mode {'off' if ok_eco and on else 'default'}, priority {'above normal' if ok_pri and on else 'normal'}"


def boost_thread(level=THREAD_PRIORITY_ABOVE_NORMAL):
    """Call from inside a thread to raise that thread's priority."""
    kernel32.SetThreadPriority(kernel32.GetCurrentThread(), level)
