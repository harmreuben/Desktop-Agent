# PyInstaller build file for DeskAgent.  Build with:  scripts\build_release.ps1
# Produces dist\DeskAgent\ with DeskAgent.exe (the app) and deskagent-cli.exe (commands), sharing one folder.
# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
WINDOWS = sys.platform == "win32"
sys.path.insert(0, str(ROOT))  # so the collect_* helpers can import the deskagent package itself

datas, binaries, hidden = [], [], []
# Loaded by name at run time (importlib.resources), so the import analysis cannot see them:
for sql in sorted((ROOT / "deskagent" / "database" / "migrations").glob("*.sql")):
    datas.append((str(sql), "deskagent/database/migrations"))
hidden += collect_submodules("deskagent") + ["deskagent.database.migrations"]
if "deskagent.database.migrations" not in hidden or len(hidden) < 20:
    raise SystemExit("Could not list DeskAgent's modules; run the build from the project folder.")

# Packages that carry data files or native parts the analysis cannot see.
for package in ("playwright", "rapidocr_onnxruntime", "onnxruntime", "pptx", "docx", "send2trash"):
    try:
        d, b, h = collect_all(package)
    except Exception:  # not installed on this build machine
        continue
    datas += d
    binaries += b
    hidden += h

if WINDOWS:
    hidden += collect_submodules("pywinauto") + collect_submodules("comtypes") + ["win32timezone", "pythoncom",
                                                                                     "pywintypes", "xlwings"]

common = dict(pathex=[str(ROOT)], binaries=binaries, datas=datas, hiddenimports=hidden,
              excludes=["tkinter", "matplotlib", "IPython", "pytest", "tests"], noarchive=False)

app_analysis = Analysis([str(ROOT / "packaging" / "deskagent_app.py")], **common)
cli_analysis = Analysis([str(ROOT / "packaging" / "deskagent_cli.py")], **common)

icon = ROOT / "packaging" / "deskagent.ico"
icon_arg = str(icon) if icon.exists() else None
version_file = ROOT / "packaging" / "version_info.txt"
version_arg = str(version_file) if (WINDOWS and version_file.exists()) else None

app_exe = EXE(PYZ(app_analysis.pure), app_analysis.scripts, [], exclude_binaries=True, name="DeskAgent",
              console=False, icon=icon_arg, version=version_arg, upx=False)
cli_exe = EXE(PYZ(cli_analysis.pure), cli_analysis.scripts, [], exclude_binaries=True, name="deskagent-cli",
              console=True, icon=icon_arg, version=version_arg, upx=False)

COLLECT(app_exe, app_analysis.binaries, app_analysis.datas,
        cli_exe, cli_analysis.binaries, cli_analysis.datas,
        strip=False, upx=False, name="DeskAgent")
