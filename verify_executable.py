"""End-to-end portable EXE validation on copies, never rename original samples."""
from pathlib import Path
import csv
import json
import shutil
import subprocess
import sys
import time
from fits_quality import VERSION, fingerprint
from test_fits_quality import star_field, save
from astropy.io import fits
import numpy as np

root = Path(__file__).resolve().parent.parent
exe = root / f'FITS星点筛选器_v{VERSION}' / 'FITS星点筛选器.exe'
work = root / 'FITS星点筛选器源码' / '_exe_validation_v21'
work.mkdir(exist_ok=True)
samples = sorted((root / '测试Fits文件').glob('*.fits'))
selected = [next(p for p in samples if p.name.startswith('failed_')),
            next(p for p in samples if not p.name.startswith('failed_'))]
for p in selected:
    shutil.copy2(p, work / p.name)
compressed = work/'压缩星场.fits.fz'
if not compressed.exists():
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(star_field().astype('uint16'))]).writeto(compressed)
before = {p.name: fingerprint(p) for p in work.iterdir() if p.name.lower().endswith(('.fits', '.fz'))}


def run(*args, folder=work):
    t = time.perf_counter()
    result = subprocess.run([str(exe), str(folder), *args, '--no-pause'], cwd=root,
                            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
    print(result.stdout, flush=True)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return time.perf_counter()-t


preview_time = run('--preview', '--workers', '2')
assert all(fingerprint(work/name) == digest for name, digest in before.items())
rename_time = run('--workers', '2')
assert len(list(work.glob('FQ_*'))) == len(before)
run('--workers', '1')
assert len(list(work.glob('FQ_*'))) == len(before)
run('--undo')
assert all(fingerprint(work/name) == digest for name, digest in before.items())
assert not list(work.glob('FQ_*'))

# Test the central product promise: with no folder argument, scan beside the EXE
# even when the process working directory is somewhere else.
portable = root / 'FITS星点筛选器源码' / '_portable_location_v21'
portable.mkdir(exist_ok=True)
local_exe = portable/exe.name
shutil.copy2(exe, local_exe)
probe = portable/'默认位置测试.fits'
if not probe.exists():
    save(probe, star_field())
digest = fingerprint(probe)
result = subprocess.run([str(local_exe), '--no-pause'], cwd=root, capture_output=True,
                        text=True, encoding='utf-8', errors='replace', timeout=120)
print(result.stdout, flush=True)
assert result.returncode == 0, result.stderr
assert not probe.exists() and len(list(portable.glob('FQ_*.fits'))) == 1
result = subprocess.run([str(local_exe), '--undo', '--no-pause'], cwd=root, capture_output=True,
                        text=True, encoding='utf-8', errors='replace', timeout=120)
assert result.returncode == 0 and fingerprint(probe) == digest
print(json.dumps(dict(result='PASS', copied_files=len(before), original_samples_unchanged=True,
                      default_exe_directory='PASS', preview_seconds=round(preview_time,2),
                      rename_seconds=round(rename_time,2)), ensure_ascii=False))
