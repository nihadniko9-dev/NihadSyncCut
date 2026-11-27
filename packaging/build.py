"""Build the portable Windows app: dist/NihadSyncCut/NihadSyncCut.exe and a release zip.

usage: python packaging/build.py --ffmpeg-dir <folder with ffmpeg.exe and ffprobe.exe>

The ffmpeg folder is copied as-is into NihadSyncCut/bin (DLLs of a shared build
included). Releases use the LGPL build from github.com/BtbN/FFmpeg-Builds; see
.github/workflows/build.yml.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / 'packaging'
BUILD = ROOT / 'build'
DIST = ROOT / 'dist'
NAME = 'NihadSyncCut'


def version() -> str:
    text = (ROOT / 'syncut' / '__init__.py').read_text(encoding='utf-8')
    return re.search(r"__version__ = '([^']+)'", text)[1]


def version_numbers(text: str) -> tuple[int, int, int, int]:
    parts = [int(p) for p in re.findall(r'\d+', text)[:3]]
    return (*parts, *([0] * (3 - len(parts))), 0)


def version_resource(path: Path, text: str) -> None:
    """Windows file properties (right-click > Properties > Details)."""
    numbers = version_numbers(text)
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Nihad Jiad Yousef'),
      StringStruct('FileDescription', 'Nihad SyncCut'),
      StringStruct('FileVersion', '{text}'),
      StringStruct('InternalName', '{NAME}'),
      StringStruct('LegalCopyright', 'Nihad Jiad Yousef'),
      StringStruct('OriginalFilename', '{NAME}.exe'),
      StringStruct('ProductName', 'Nihad SyncCut'),
      StringStruct('ProductVersion', '{text}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""", encoding='utf-8')


def check_ffmpeg(folder: Path) -> None:
    for tool in ('ffmpeg.exe', 'ffprobe.exe'):
        exe = folder / tool
        if not exe.is_file():
            sys.exit(f'{exe} not found. Pass --ffmpeg-dir with ffmpeg.exe and ffprobe.exe.')
        result = subprocess.run([str(exe), '-hide_banner', '-version'], capture_output=True, text=True)
        if result.returncode:
            sys.exit(f'{exe} does not run (missing DLLs?).')
        if 'enable-nonfree' in result.stdout or 'enable-tvai' in result.stdout:
            sys.exit(f'{exe} is a non-redistributable build. Use an LGPL or GPL build.')


def pyinstaller(icon: Path, version_file: Path) -> None:
    sep = ';'
    args = [
        sys.executable, '-m', 'PyInstaller', str(PACKAGING / 'launch.py'),
        '--name', NAME, '--windowed', '--noconfirm', '--clean',
        '--icon', str(icon), '--version-file', str(version_file),
        '--distpath', str(DIST), '--workpath', str(BUILD / 'pyinstaller'), '--specpath', str(BUILD),
        '--add-data', f'{ROOT / "syncut" / "ui"}{sep}syncut/ui',
        '--add-data', f'{ROOT / "Guide.html"}{sep}.',
        '--collect-submodules', 'syncut',
        '--exclude-module', 'pytest',
    ]
    for model in sorted((ROOT / 'models').glob('*.onnx')):  # speaker recognition / VAD models, if present
        args += ['--add-data', f'{model}{sep}models']
    args += ['--collect-binaries', 'onnxruntime']
    subprocess.run(args, check=True, cwd=ROOT)


def assemble(ffmpeg: Path, text: str) -> Path:
    app = DIST / NAME
    shutil.copytree(ffmpeg, app / 'bin', dirs_exist_ok=True)
    for name in ('README.md', 'LICENSE'):
        if (ROOT / name).is_file():
            shutil.copy(ROOT / name, app / name)
    shutil.copy(PACKAGING / 'THIRD_PARTY.txt', app / 'THIRD_PARTY.txt')
    archive = DIST / f'{NAME}-{text}-win64.zip'
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(app.rglob('*')):
            if path.is_file():
                z.write(path, Path(NAME) / path.relative_to(app))
    return archive


def main() -> None:
    parser = argparse.ArgumentParser(description='Build the Nihad SyncCut Windows app.')
    parser.add_argument('--ffmpeg-dir', required=True, type=Path)
    parser.add_argument('--no-zip', action='store_true')
    args = parser.parse_args()
    check_ffmpeg(args.ffmpeg_dir)

    text = version()
    BUILD.mkdir(exist_ok=True)
    icon = PACKAGING / 'icon.ico'
    if not icon.is_file():
        subprocess.run([sys.executable, str(PACKAGING / 'make_icon.py'), str(icon)], check=True)
    version_file = BUILD / 'version_info.txt'
    version_resource(version_file, text)

    pyinstaller(icon, version_file)
    if args.no_zip:
        shutil.copytree(args.ffmpeg_dir, DIST / NAME / 'bin', dirs_exist_ok=True)
        print(f'built {DIST / NAME}')
        return
    archive = assemble(args.ffmpeg_dir, text)
    size = sum(p.stat().st_size for p in (DIST / NAME).rglob('*') if p.is_file())
    print(f'built {DIST / NAME} ({size / 2**20:.0f} MB) and {archive.name} ({archive.stat().st_size / 2**20:.0f} MB)')


if __name__ == '__main__':
    main()
