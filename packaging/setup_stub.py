"""DotGesture-Setup.exe: installs DotGesture for the current user (no admin rights needed).

    DotGesture-Setup.exe                 window with options
    DotGesture-Setup.exe /S [/D=path]    silent install
    "Uninstall DotGesture.exe" --uninstall [/S]

Installs to %LocalAppData%\\Programs\\DotGesture, adds Start menu (and optional desktop /
start-with-Windows) shortcuts and an entry in Settings > Apps. Settings and taught gestures
live in %APPDATA%\\DotGesture and survive updates.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import winreg
import zipfile

APP = "DotGesture"
VERSION = "1.0.0"
EXE = "DotGesture.exe"
UNINSTALLER = "Uninstall DotGesture.exe"
REG = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\DotGesture"
DEFAULT_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", APP)
DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP)
PROGRAMS = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")
STARTUP = os.path.join(PROGRAMS, "Startup")
DESKTOP = os.path.join(os.path.expanduser("~"), "Desktop")
NO_WINDOW = 0x08000000

BG, PANEL, LINE, TEXT, MUTED, RED = "#0A0A0C", "#131316", "#25252B", "#F5F5F7", "#8E8E99", "#D71921"


def res(name):
    return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), name)


def msg(text, title=APP, flags=0x40):
    return ctypes.windll.user32.MessageBoxW(None, text, title, flags)


# ---- helpers -------------------------------------------------------------------------
def shortcut(path, target, args="", icon=None, workdir=None):
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:DG_LNK);"
          "$s.TargetPath=$env:DG_TGT;$s.Arguments=$env:DG_ARGS;$s.WorkingDirectory=$env:DG_WD;"
          "$s.IconLocation=$env:DG_ICO;$s.Description='Control your PC with hand gestures';$s.Save()")
    env = dict(os.environ, DG_LNK=path, DG_TGT=target, DG_ARGS=args,
               DG_WD=workdir or os.path.dirname(target), DG_ICO=(icon or target) + ",0")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   env=env, creationflags=NO_WINDOW, check=True, capture_output=True)


def links():
    return [os.path.join(PROGRAMS, APP + ".lnk"), os.path.join(DESKTOP, APP + ".lnk"),
            os.path.join(STARTUP, APP + ".lnk")]


def stop_running(install_dir):
    """Ask a running DotGesture to quit (it releases the camera), then make sure."""
    cmd = os.path.join(DATA_DIR, "run", "command")
    exe = os.path.normcase(os.path.join(install_dir, EXE))
    running = lambda: [p for p in _procs() if os.path.normcase(p[1]) == exe]
    if not running():
        return
    try:
        os.makedirs(os.path.dirname(cmd), exist_ok=True)
        with open(cmd, "w") as f:
            f.write("quit")
    except OSError:
        pass
    for _ in range(40):
        if not running():
            return
        time.sleep(0.2)
    for pid, _ in running():
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], creationflags=NO_WINDOW, capture_output=True)
    time.sleep(1)


def _procs():
    ps = "Get-CimInstance Win32_Process -Filter \"Name='DotGesture.exe'\" | ForEach-Object { \"$($_.ProcessId)|$($_.ExecutablePath)\" }"
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=NO_WINDOW,
                         capture_output=True, text=True).stdout
    return [(int(a), b) for a, _, b in (l.partition("|") for l in out.splitlines() if "|" in l)]


def dir_size_kb(d):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(d) for f in fs) // 1024


# ---- install / uninstall -----------------------------------------------------------------
def check_target(target):
    """The install folder is emptied before copying, so it must be new, empty, or an earlier
    DotGesture install: never a folder of the user's own files (typed by mistake)."""
    t = os.path.abspath(target)
    bare = t.rstrip("\\/")
    if os.path.dirname(bare) == bare or len(bare) <= 3:
        raise ValueError("Choose a folder, not a whole drive.")
    if os.path.isdir(t) and os.listdir(t) and not os.path.isfile(os.path.join(t, EXE)):
        raise ValueError(f"{t} already has other files in it. Choose an empty folder "
                         f"(or one ending in \\{APP}).")
    return t


def install(target, desktop=True, startup=False, progress=lambda f, t: None):
    target = check_target(target)
    progress(0.02, "Closing DotGesture if it's running…")
    stop_running(target)
    progress(0.05, "Removing the old version…")
    if os.path.isdir(target):
        for name in os.listdir(target):
            p = os.path.join(target, name)
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
    os.makedirs(target, exist_ok=True)
    with zipfile.ZipFile(res("payload.zip")) as z:
        items = z.infolist()
        total = sum(i.file_size for i in items) or 1
        done = 0
        for i in items:
            z.extract(i, target)
            done += i.file_size
            progress(0.05 + 0.85 * done / total, "Copying files…")
    progress(0.92, "Adding shortcuts…")
    exe = os.path.join(target, EXE)
    if getattr(sys, "frozen", False):
        shutil.copy2(sys.executable, os.path.join(target, UNINSTALLER))
    shortcut(links()[0], exe)
    if desktop:
        shortcut(links()[1], exe)
    elif os.path.exists(links()[1]):
        os.remove(links()[1])
    if startup:
        shortcut(links()[2], exe, "--hidden")
    elif os.path.exists(links()[2]):
        os.remove(links()[2])
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG) as k:
        for name, val in [("DisplayName", APP), ("DisplayVersion", VERSION), ("Publisher", APP),
                          ("DisplayIcon", exe), ("InstallLocation", target),
                          ("UninstallString", f'"{os.path.join(target, UNINSTALLER)}" --uninstall'),
                          ("QuietUninstallString", f'"{os.path.join(target, UNINSTALLER)}" --uninstall /S')]:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, dir_size_kb(target))
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
    progress(1.0, "Done")
    return exe


def installed_dir():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG) as k:
            return winreg.QueryValueEx(k, "InstallLocation")[0]
    except OSError:
        return None


def uninstall(silent=False):
    target = installed_dir() or os.path.dirname(os.path.abspath(sys.executable))
    if not silent and msg(f"Remove {APP} from this PC?", flags=0x24) != 6:
        return 1
    wipe_data = (not silent) and os.path.isdir(DATA_DIR) and msg(
        "Also delete your settings and taught gestures?\n\nChoose No to keep them for a later reinstall.",
        flags=0x124) == 6
    stop_running(target)
    for l in links():
        if os.path.exists(l):
            os.remove(l)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG)
    except OSError:
        pass
    if wipe_data:
        shutil.rmtree(DATA_DIR, ignore_errors=True)
    # This uninstaller runs from inside the folder, so the folder goes once it has exited.
    if os.path.isdir(target) and os.path.basename(target.rstrip("\\/")).lower() == APP.lower():
        # Fallback: antivirus can keep a just-run unsigned exe open for minutes. Whatever is
        # still there then goes at the next sign-in.
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\RunOnce") as k:
                winreg.SetValueEx(k, "DotGestureCleanup", 0, winreg.REG_SZ,
                                  f'cmd /c if exist "{target}" rmdir /s /q "{target}"')
        except OSError:
            pass
        # retried: the uninstaller's own file stays locked until it has fully exited
        cleanup = (f'cmd /c for /l %i in (1,1,15) do (ping 127.0.0.1 -n 2 >nul & rmdir /s /q "{target}" 2>nul'
                   f' & if not exist "{target}" exit)')
        # own hidden console, and out of this process's job so it outlives the uninstaller
        for flags in (NO_WINDOW | 0x00000200 | 0x01000000, NO_WINDOW | 0x00000200):
            try:
                subprocess.Popen(cleanup, creationflags=flags, close_fds=True)
                break
            except OSError:
                continue
    if not silent:
        msg(f"{APP} was removed.")
    return 0


# ---- window -------------------------------------------------------------------------------
def gui():
    import tkinter as tk
    from tkinter import filedialog, ttk

    root = tk.Tk()
    root.title(f"Install {APP}")
    root.configure(bg=BG)
    root.resizable(False, False)
    try:
        root.iconbitmap(res("app.ico"))
    except tk.TclError:
        pass
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure("TCheckbutton", background=BG, foreground=TEXT, font=("Segoe UI", 10))
    st.map("TCheckbutton", background=[("active", BG)])
    st.configure("Bar.Horizontal.TProgressbar", troughcolor=LINE, background=RED, bordercolor=BG,
                 lightcolor=RED, darkcolor=RED, thickness=6)

    pad = dict(padx=28)
    try:
        logo = tk.PhotoImage(file=res("icon.png")).subsample(4, 4)
        tk.Label(root, image=logo, bg=BG).pack(anchor="w", pady=(24, 6), **pad)
        root._logo = logo
    except tk.TclError:
        pass
    head = tk.Frame(root, bg=BG)
    head.pack(anchor="w", **pad)
    tk.Label(head, text=APP, bg=BG, fg=TEXT, font=("Cascadia Mono", 20, "bold")).pack(side="left")
    tk.Label(head, text=".", bg=BG, fg=RED, font=("Cascadia Mono", 20, "bold")).pack(side="left")
    tk.Label(root, text="Control your PC with hand gestures through the webcam.", bg=BG, fg=MUTED,
             font=("Segoe UI", 10)).pack(anchor="w", pady=(2, 16), **pad)

    tk.Label(root, text="Install to", bg=BG, fg=TEXT, font=("Segoe UI Semibold", 10)).pack(anchor="w", **pad)
    row = tk.Frame(root, bg=BG)
    row.pack(fill="x", pady=(4, 12), **pad)
    target = tk.StringVar(value=installed_dir() or DEFAULT_DIR)
    tk.Entry(row, textvariable=target, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
             highlightthickness=1, highlightbackground=LINE, highlightcolor=MUTED, font=("Segoe UI", 10),
             width=46).pack(side="left", ipady=6, fill="x", expand=True)

    def browse():
        d = filedialog.askdirectory(parent=root, initialdir=os.path.dirname(target.get()))
        if d:
            target.set(os.path.join(os.path.normpath(d), APP))
    tk.Button(row, text="Change…", command=browse, bg=PANEL, fg=TEXT, activebackground=LINE,
              activeforeground=TEXT, relief="flat", padx=12, font=("Segoe UI", 10)).pack(side="left", padx=(8, 0), ipady=3)

    desk, start, launch = tk.BooleanVar(value=True), tk.BooleanVar(value=False), tk.BooleanVar(value=True)
    ttk.Checkbutton(root, text="Desktop shortcut", variable=desk).pack(anchor="w", **pad)
    ttk.Checkbutton(root, text="Start with Windows (in the background, camera on)", variable=start).pack(anchor="w", **pad)
    ttk.Checkbutton(root, text="Open DotGesture when done", variable=launch).pack(anchor="w", **pad)

    bar = ttk.Progressbar(root, style="Bar.Horizontal.TProgressbar", maximum=1.0)
    status = tk.Label(root, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9))
    foot = tk.Frame(root, bg=BG)
    foot.pack(fill="x", pady=(20, 24), **pad)
    go = tk.Button(foot, text="Install", bg=TEXT, fg=BG, activebackground="#ffffff", activeforeground=BG,
                   relief="flat", padx=22, pady=6, font=("Segoe UI Semibold", 10))
    go.pack(side="right")
    tk.Button(foot, text="Cancel", command=root.destroy, bg=PANEL, fg=TEXT, activebackground=LINE,
              activeforeground=TEXT, relief="flat", padx=16, pady=6, font=("Segoe UI", 10)).pack(side="right", padx=8)

    def progress(f, text):
        root.after(0, lambda: (bar.configure(value=f), status.configure(text=text)))

    def finished(exe, err):
        if err:
            go.configure(state="normal", text="Try again")
            status.configure(text="Install failed: " + err, fg="#FF6B72")
            return
        if launch.get():
            subprocess.Popen([exe], cwd=os.path.dirname(exe), close_fds=True)
        status.configure(text=f"{APP} is installed. Find it in the Start menu.", fg="#3DDC84")
        go.configure(text="Close", state="normal", command=root.destroy)

    def run():
        go.configure(state="disabled")
        bar.pack(fill="x", before=foot, pady=(18, 4), **pad)
        status.pack(anchor="w", before=foot, **pad)
        t = os.path.normpath(target.get().strip() or DEFAULT_DIR)

        def work():
            try:
                exe = install(t, desk.get(), start.get(), progress)
                root.after(0, lambda: finished(exe, None))
            except Exception as e:
                root.after(0, lambda e=e: finished(None, str(e)))
        threading.Thread(target=work, daemon=True).start()
    go.configure(command=run)
    root.update_idletasks()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
    root.mainloop()
    return 0


def close_splash():
    try:
        import pyi_splash  # shown by the exe while it unpacks itself
        pyi_splash.close()
    except Exception:
        pass


def main():
    close_splash()
    args = sys.argv[1:]
    silent = any(a.upper() == "/S" for a in args)
    if "--uninstall" in args:
        return uninstall(silent)
    if silent:
        d = next((a[3:] for a in args if a.upper().startswith("/D=")), installed_dir() or DEFAULT_DIR)
        install(os.path.normpath(d), desktop="/NODESKTOP" not in [a.upper() for a in args])
        return 0
    return gui()


if __name__ == "__main__":
    sys.exit(main())
