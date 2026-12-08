# PyInstaller one-folder build.  This file deliberately names only local,
# reviewable inputs; no user or private corpus files are bundled.
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parents[1]
frontend_dir = root / "src" / "fire_planner" / "local" / "frontend"

a = Analysis(
    [str(root / "packaging" / "windows" / "launcher.py")],
    pathex=[str(root / "src")],
    binaries=[],
    datas=[
        (str(frontend_dir), "fire_planner/local/frontend"),
        (str(root / "packaging" / "windows" / "demo"), "demo"),
        (str(root / "packaging" / "windows" / "QUICKSTART_RU.md"), "."),
        (str(root / "packaging" / "windows" / "VERSION.txt"), "."),
        (str(root / "packaging" / "windows" / "THIRD_PARTY_NOTICES.md"), "."),
    ],
    hiddenimports=collect_submodules("fire_planner.local"),
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="fire-planner", console=True)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="fire-planner",
)
