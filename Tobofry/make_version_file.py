"""Writes version_info.txt for PyInstaller so Windows shows 'Dr. Gurumurthy' in the exe's Properties > Details."""
import re
import sys
from pathlib import Path

src = Path(__file__).with_name("tobofry") / "version.py"
v = re.search(r'__version__\s*=\s*"([^"]+)"', src.read_text()).group(1)
parts = [int(x) for x in re.findall(r"\d+", v)][:4] + [0] * 4
t = tuple(parts[:4])
Path(sys.argv[1] if len(sys.argv) > 1 else "version_info.txt").write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'Dr. Gurumurthy'),
    StringStruct('FileDescription', 'Tobofry - AI research workstation'),
    StringStruct('FileVersion', '{v}'),
    StringStruct('InternalName', 'Tobofry'),
    StringStruct('LegalCopyright', '\\u00a9 2026 Dr. Gurumurthy'),
    StringStruct('OriginalFilename', 'Tobofry.exe'),
    StringStruct('ProductName', 'Tobofry (created by Dr. Gurumurthy)'),
    StringStruct('ProductVersion', '{v}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""", encoding="utf-8")
print("version file for", v)
