# PyInstaller recipe for DotGesture.exe (one folder: DotGesture.exe + _internal\).
# Build with packaging\build.ps1, which also makes the Setup installer.
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [
    (os.path.join(ROOT, "dotgesture", "ui"), os.path.join("dotgesture", "ui")),
    (os.path.join(ROOT, "models", "hand_landmarker.task"), "models"),
    (os.path.join(ROOT, "models", "face_detection_yunet_2023mar.onnx"), "models"),    # face lock
    (os.path.join(ROOT, "models", "face_recognition_sface_2021dec.onnx"), "models"),
    (os.path.join(ROOT, "assets", "icon.png"), "assets"),
    (os.path.join(ROOT, "assets", "app.ico"), "assets"),
]
datas += collect_data_files("mediapipe", excludes=["**/*.py", "**/testdata/**"])
binaries = collect_dynamic_libs("mediapipe")
hiddenimports = collect_submodules("mediapipe.tasks.python")

a = Analysis(
    [os.path.join(ROOT, "main.pyw")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["sounddevice", "IPython",
              "jax", "tensorflow", "torch", "PyInstaller"],
    noarchive=False,
)
# The webcam is read through DirectShow; OpenCV's FFmpeg video-file plugin (40 MB) is unused.
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="DotGesture",
    icon=os.path.join(ROOT, "assets", "app.ico"),
    console=bool(os.environ.get("DG_CONSOLE")),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="DotGesture", upx=False)
