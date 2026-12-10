"""Prepare readable launchers and preserve installed component notices."""
from pathlib import Path
import importlib.metadata as md
import hashlib
import json
import shutil
import sys
import zipfile

from fits_quality import VERSION

source = Path(__file__).resolve().parent
release = source.parent/f'FITS星点筛选器_v{VERSION}'
executable = release/'FITS星点筛选器.exe'
if not executable.is_file():
    sys.exit(f'Build the executable first: {executable}')
for name, flag in [('只统计不改名.bat', '--preview'), ('恢复原文件名.bat', '--undo'),
                   ('单进程兼容模式.bat', '--workers 1')]:
    content = f'@echo off\r\nchcp 65001 >nul\r\n"%~dp0FITS星点筛选器.exe" {flag} %*\r\n'
    (release/name).write_bytes(content.encode('utf-8'))
notices = release/'第三方许可'
notices.mkdir(exist_ok=True)
versions = {}
for package in ['numpy','scipy','astropy','sep','pyerfa','astropy-iers-data','PyYAML',
                'packaging','typing_extensions','setuptools','pyinstaller']:
    dist = md.distribution(package)
    versions[package] = dist.version
    folder = notices/f'{package}-{dist.version}'
    folder.mkdir(exist_ok=True)
    for f in dist.files or []:
        path = Path(str(f))
        if any(word in path.name.upper() for word in ('LICENSE', 'COPYING', 'AUTHORS')):
            origin = Path(dist.locate_file(f))
            if origin.is_file():
                dest = folder/path.name
                if dest.exists() and dest.read_bytes() != origin.read_bytes():
                    dest = folder/(path.parent.name+'_'+path.name)
                shutil.copyfile(origin, dest)
    (folder/'METADATA.txt').write_text(dist.read_text('METADATA') or '', encoding='utf-8')
python_license = Path(sys.base_prefix)/'LICENSE.txt'
if python_license.exists():
    shutil.copyfile(python_license, notices/'Python-LICENSE.txt')
for component in ('tcl8.6', 'tk8.6'):
    license_path = Path(sys.base_prefix)/'tcl'/component/'license.terms'
    if license_path.is_file():
        shutil.copyfile(license_path, notices/f'{component}-LICENSE.txt')
(release/'使用说明.txt').write_text((source/'GUI使用说明.txt').read_text(encoding='utf-8'), encoding='utf-8-sig')
(release/'LICENSE').write_bytes((source/'LICENSE').read_bytes())
(notices/'组件版本.json').write_text(json.dumps(versions, indent=2), encoding='utf-8')
with zipfile.ZipFile(release/'完整源码.zip', 'w', zipfile.ZIP_DEFLATED) as z:
    for name in ['fits_quality.py', 'cpu_parallel.py', 'classification.py', 'gui.py', 'gui_logic.py',
                 'launcher.py', 'requirements.txt', 'README.md', 'GUI使用说明.txt', 'build.ps1',
                 'test_fits_quality.py', 'test_cpu_parallel.py', 'test_classification.py', 'test_gui_logic.py', 'test_gui_widgets.py',
                 'verify_executable.py', 'prepare_release.py', 'FITS星点筛选器.spec',
                 'LICENSE', 'hooks/hook-astropy.py']:
        z.write(source/name, 'FITS星点筛选器源码/'+name)
    for path in sorted((source/'docs').rglob('*')):
        if path.is_file():
            z.write(path, f'FITS星点筛选器源码/{path.relative_to(source).as_posix()}')
digest = hashlib.sha256(executable.read_bytes()).hexdigest()
(release/'程序校验SHA256.txt').write_text(
    f'{digest}  {executable.name}\n', encoding='utf-8')
archive = source.parent/f'FITS-Star-Quality-Selector_v{VERSION}_win64_portable.zip'
with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
    for path in sorted(release.rglob('*')):
        if path.is_file() and not path.is_symlink():
            z.write(path, str(path.relative_to(release.parent)))
with zipfile.ZipFile(archive) as z:
    assert z.testzip() is None
    assert hashlib.sha256(z.read(f'{release.name}/{executable.name}')).hexdigest() == digest
print(f'Portable ZIP verified: {archive}; EXE SHA256: {digest}')
