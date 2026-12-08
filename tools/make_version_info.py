"""Writes build/version_info.txt (Windows version resource for PyInstaller) from core.APP_VERSION.

A proper version resource (product name, company, description, version) makes the exe look less
anonymous to antivirus heuristics and is required for code signing via SignPath."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

with open(os.path.join(ROOT, "src", "core.py"), encoding="utf-8") as f:
    version = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', f.read(), re.M).group(1)
nums = [int(x) for x in re.findall(r"\d+", version)[:3]]
nums += [0] * (4 - len(nums))
tup = tuple(nums)

text = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={tup}, prodvers={tup}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', 'Magifier (open source, github.com/Tenshinzo/magifier)'),
        StringStruct('FileDescription', 'Magifier - print-ready proxy cards with custom artwork'),
        StringStruct('FileVersion', '{version}'),
        StringStruct('InternalName', 'Magifier'),
        StringStruct('LegalCopyright', 'Copyright (c) Tenshinzo'),
        StringStruct('OriginalFilename', 'Magifier.exe'),
        StringStruct('ProductName', 'Magifier'),
        StringStruct('ProductVersion', '{version}')])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""

os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
out = os.path.join(ROOT, "build", "version_info.txt")
with open(out, "w", encoding="utf-8") as f:
    f.write(text)
print(f"version_info.txt for {version}")
