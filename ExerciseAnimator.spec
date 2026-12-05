import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all


ROOT = Path(SPECPATH)
PACKED_TEMPLATE = ROOT / "installer_build" / "template.blend"
INCLUDE_TEMPLATE = os.environ.get("EXERCISE_ANIMATOR_NO_TEMPLATE") != "1"

if INCLUDE_TEMPLATE and not PACKED_TEMPLATE.is_file():
    raise SystemExit(
        "Packed template is missing. Run build-installer.ps1 to prepare it."
    )

datas = [
    (str(ROOT / "tom.jpg"), "."),
    (str(ROOT / "Coachen_logo_green_white.png"), "."),
    (str(ROOT / "music.mp3"), "."),
    (str(ROOT / "app_version.txt"), "."),
    (str(ROOT / "apply_sketch_in_blender.py"), "."),
    (str(ROOT / "THIRD_PARTY_NOTICES.txt"), "."),
    (str(ROOT / "textures"), "textures"),
]
if INCLUDE_TEMPLATE:
    datas.append((str(PACKED_TEMPLATE), "."))

binaries = []
hiddenimports = [
    "firebase_client",
    "firestore_exercise_store",
    "firebase_video_uploader",
    "moviepy.audio.AudioClip",
    "moviepy.video.io.VideoFileClip",
]

for package in ("firebase_admin", "moviepy", "pygame", "tkfontawesome", "tksvg"):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas.extend(package_datas)
    binaries.extend(package_binaries)
    hiddenimports.extend(package_hiddenimports)

analysis = Analysis(
    [str(ROOT / "floorball_sketch.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "ollama",
        "tkinterdnd2",
    ],
    noarchive=False,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="ExerciseAnimator",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
)
collection = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=True,
    name="ExerciseAnimator",
)
