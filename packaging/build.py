"""Builds dist\\DotGesture-Setup.exe.

    .venv\\Scripts\\python.exe packaging\\build.py

1. DotGesture.exe (PyInstaller, one folder) from DotGesture.spec
2. that folder zipped (LZMA) as the installer's payload
3. the installer itself (PyInstaller, one file) from setup_stub.py
"""
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(HERE, "build")
OUT = os.path.join(ROOT, "dist")


def pyinstaller(*args):
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", *args],
                   cwd=HERE, check=True)


def main():
    setup_only = "--setup-only" in sys.argv   # reuse the last DotGesture.exe build
    payload = os.path.join(BUILD, "payload.zip")
    if not setup_only:
        build_app(payload)
    build_setup(payload)


def build_app(payload):
    print("1/3  Building DotGesture.exe…")
    pyinstaller("DotGesture.spec", "--distpath", os.path.join(BUILD, "dist"),
                "--workpath", os.path.join(BUILD, "work"))
    app = os.path.join(BUILD, "dist", "DotGesture")

    print("2/3  Packing it…")
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_LZMA) as z:
        for root, _, files in os.walk(app):
            for f in files:
                p = os.path.join(root, f)
                z.write(p, os.path.relpath(p, app))



def build_setup(payload):
    print("3/3  Building the installer…")
    sep = os.pathsep
    pyinstaller("setup_stub.py", "--onefile", "--windowed", "--name", "DotGesture-Setup",
                "--icon", os.path.join(ROOT, "assets", "app.ico"),
                "--splash", os.path.join(HERE, "splash.png"),
                "--add-data", f"{payload}{sep}.",
                "--add-data", f"{os.path.join(ROOT, 'assets', 'icon.png')}{sep}.",
                "--add-data", f"{os.path.join(ROOT, 'assets', 'app.ico')}{sep}.",
                "--distpath", OUT, "--workpath", os.path.join(BUILD, "work-setup"),
                "--specpath", os.path.join(BUILD, "work-setup"))
    exe = os.path.join(OUT, "DotGesture-Setup.exe")
    print(f"Done: {exe}  ({os.path.getsize(exe) / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
