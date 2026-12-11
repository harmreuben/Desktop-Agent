"""Writes packaging/version_info.txt (the version shown in the .exe properties) from deskagent.__version__."""

import sys
from pathlib import Path

# Run as `python packaging\make_version_info.py`: Python then only looks next to this file, so add the
# project folder (one level up) to find the deskagent package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from deskagent import APP_NAME, __version__  # noqa: E402

parts = [int(p) for p in (__version__.split(".") + ["0", "0", "0"])[:4]]
text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={tuple(parts)}, prodvers={tuple(parts)}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Johnson'),
      StringStruct('FileDescription', '{APP_NAME} - AI desktop agent'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
target = Path(__file__).with_name("version_info.txt")
target.write_text(text, encoding="utf-8")
print(f"Wrote {target} for version {__version__}")
