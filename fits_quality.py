"""Measure stellar PSFs in FITS light frames without modifying image contents.

Original implementation using Astropy, SEP and SciPy. See README.md for
measurement conventions, provenance and practical limitations.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from contextlib import contextmanager, closing
from cpu_parallel import (available_memory, available_cpus, worker_limit, ordered_jobs,
                          MIB, ProcessingCancelled, check_cancel)

# Prevent many BLAS threads competing over the small PSF fits.
for _variable in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS',
                  'BLIS_NUM_THREADS', 'VECLIB_MAXIMUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_variable] = '1'
import numpy as np
from astropy.io import fits
import sep
from scipy.optimize import least_squares
from scipy.spatial import cKDTree

VERSION = "2.12"
SUFFIXES = (".fits", ".fit", ".fts", ".fits.fz", ".fit.fz", ".fts.fz", ".fits.gz", ".fit.gz", ".fts.gz")
PREFIX = re.compile(r"^FQ_(?:F\d{3}\.\d{2}_E\d\.\d{2}_N\d{4,}|REVIEW_N\d{4,}|ERROR)__")
CALIBRATION = re.compile(r"\b(dark|bias|flat|offset|darkflat|flatdark)\b", re.I)
BAYER_PATTERNS = ("RGGB", "BGGR", "GRBG", "GBRG")


@dataclass
class Config:
    threshold: float = 5.0
    max_stars: int = 200
    min_stars: int = 10
    saturation: float | None = None
    cfa: str = "auto"


@dataclass
class Measurement:
    status: str = "ERROR"
    fwhm: float | None = None
    major: float | None = None
    minor: float | None = None
    eccentricity: float | None = None
    hfr: float | None = None
    stars: int = 0
    detected: int = 0
    fwhm_mad: float | None = None
    background: float | None = None
    noise: float | None = None
    mode: str = ""
    width: int = 0
    height: int = 0
    filter: str = ""
    exposure: str = ""
    binning: str = ""
    camera: str = ""
    note: str = ""
    seconds: float = 0.0


def is_fits(path: Path) -> bool:
    return path.is_file() and not path.is_symlink() and path.name.lower().endswith(SUFFIXES)


def original_name(name: str) -> str:
    # Only remove our precise, namespaced prefix, never the user's own labels.
    return PREFIX.sub("", name, count=1)


def make_name(name: str, m: Measurement) -> str:
    base = original_name(name)
    if m.status == "OK":
        return f"FQ_F{m.fwhm:06.2f}_E{m.eccentricity:.2f}_N{m.stars:04d}__{base}"
    if m.status == "REVIEW":
        return f"FQ_REVIEW_N{m.stars:04d}__{base}"
    if m.status == "ERROR":
        return f"FQ_ERROR__{base}"
    return name


def _saturation(header, override):
    if override is not None:
        return override
    for key in ("SATURATE", "SATLEVEL", "SATURLEV"):
        try:
            val = float(header[key])
            if math.isfinite(val) and val > 0:
                return val
        except (KeyError, TypeError, ValueError):
            pass
    bits = int(header.get("BITPIX", -32))
    scale, zero = float(header.get("BSCALE", 1)), float(header.get("BZERO", 0))
    if bits in (8, 16, 32) and scale > 0:
        high = (255 if bits == 8 else 2 ** (bits - 1) - 1) * scale + zero
        low = (0 if bits == 8 else -(2 ** (bits - 1))) * scale + zero
        return high - 0.01 * (high - low)
    return math.inf


def bayer_pattern(header, cfa):
    if cfa == "auto":
        return str(header.get("BAYERPAT", "")).strip().upper()
    return cfa.upper()


def read_image(path: Path, config: Config):
    # memmap=False handles unsigned/scaled FITS correctly; never open in update mode.
    with fits.open(path, mode="readonly", memmap=False) as hdus:
        primary = hdus[0].header.copy()
        frame_type = str(primary.get("IMAGETYP", primary.get("FRAME", "")))
        if CALIBRATION.search(frame_type):
            return None, primary, None, 1, "CALIBRATION", math.inf
        for hdu in hdus:
            if not isinstance(hdu, (fits.PrimaryHDU, fits.ImageHDU, fits.CompImageHDU)):
                continue
            if int(hdu.header.get("NAXIS", 0)) < 2:
                continue
            header = primary.copy()
            header.update(hdu.header)
            if CALIBRATION.search(str(header.get("IMAGETYP", header.get("FRAME", "")))):
                return None, header, None, 1, "CALIBRATION", math.inf
            sat = _saturation(header, config.saturation)
            data = np.squeeze(hdu.data)
            if data.ndim == 3:
                axis3 = str(header.get("CTYPE3", "")).upper()
                if any(s in axis3 for s in ("FREQ", "WAVE", "VELO", "TIME")):
                    raise ValueError("光谱/时间数据立方体不属于单帧图像")
                if data.shape[0] == 3:
                    data = data[1]
                elif data.shape[-1] == 3:
                    data = data[..., 1]
                else:
                    raise ValueError(f"不支持多帧或多通道数据立方体 {data.shape}")
                mode, pattern = "RGB-G", ""
            elif data.ndim == 2:
                pattern = bayer_pattern(header, config.cfa)
                if pattern == "NONE":
                    pattern = ""
                if pattern and pattern not in BAYER_PATTERNS:
                    raise ValueError(f"未知拜耳阵列 {pattern}；可用 --cfa 指定")
                mode = f"CFA-{pattern}-G" if pattern else "MONO"
            else:
                raise ValueError(f"不支持的图像维度 {data.shape}")
            data = np.array(data, dtype=np.float32, order="C", copy=True)
            if min(data.shape) < 32:
                raise ValueError("图像尺寸过小，不能可靠测量星点")
            green = None
            if pattern:
                tile = np.array(list(pattern)).reshape(2, 2) == "G"
                oy = int(header.get("YBAYROFF", 0)) % 2
                ox = int(header.get("XBAYROFF", 0)) % 2
                green = np.roll(tile, (-oy, -ox), axis=(0, 1))
            return data, header, green, 2 if green is not None else 1, mode, sat
    raise ValueError("未找到二维 FITS 图像")


def detection_image(raw, green):
    if green is None:
        return raw.copy()
    h, w = raw.shape[0] // 2 * 2, raw.shape[1] // 2 * 2
    positions = np.argwhere(green)
    return np.ascontiguousarray(sum(raw[y:h:2, x:w:2] for y, x in positions) / 2)


def _gaussian(p, x, y):
    amp, cx, cy, sx, sy, rho, bg, bx, by = p
    dx, dy = (x - cx) / sx, (y - cy) / sy
    q = (dx * dx + dy * dy - 2 * rho * dx * dy) / (1 - rho * rho)
    return amp * np.exp(-0.5 * q) + bg + bx * x + by * y


def _gaussian_jacobian(p, x, y):
    amp, cx, cy, sx, sy, rho, _, _, _ = p
    dx, dy = (x - cx) / sx, (y - cy) / sy
    denom = 1 - rho * rho
    q = (dx * dx + dy * dy - 2 * rho * dx * dy) / denom
    exponential = np.exp(-0.5 * q)
    scaled = amp * exponential / denom
    center_x = scaled * (dx - rho * dy) / sx
    center_y = scaled * (dy - rho * dx) / sy
    return np.column_stack((exponential, center_x, center_y,
                            center_x * dx, center_y * dy,
                            scaled * (dx * dy - rho * q), np.ones_like(exponential), x, y))


def fit_star(raw, x, y, a, b, theta, nearest, green, noise, saturation):
    # A circular patch enclosing the PSF with a local planar background. A nearby
    # source limits its radius; blended cores are excluded, elongated stars are not.
    r = int(min(48, max(7, math.ceil(4.5 * a)), nearest * 0.45))
    if r < max(5, 2.8 * a):
        return None
    ix, iy = int(round(x)), int(round(y))
    h, w = raw.shape
    if ix - r < 0 or iy - r < 0 or ix + r >= w or iy + r >= h:
        return None
    patch = raw[iy-r:iy+r+1, ix-r:ix+r+1]
    yy, xx = np.mgrid[-r:r+1, -r:r+1]
    mask = np.isfinite(patch) & (xx * xx + yy * yy <= r * r)
    if green is not None:
        mask &= green[(yy + iy) % 2, (xx + ix) % 2]
    if np.count_nonzero(mask) < 30:
        return None
    z, px, py = patch[mask].astype(float), xx[mask], yy[mask]
    # Reject saturated or digitally clipped cores, including ADC limits below BITPIX.
    peak = float(np.max(z))
    if peak >= saturation or (np.count_nonzero(z == peak) >= 3 and peak > np.median(z) + noise * 20):
        return None
    border = (px * px + py * py) > (r * 0.75) ** 2
    bg = float(np.median(z[border]))
    amp = peak - bg
    if amp < noise * 10 or amp <= 0:
        return None
    z = (z - bg) / amp
    ct, st = math.cos(theta), math.sin(theta)
    sx = math.sqrt(a*a*ct*ct + b*b*st*st)
    sy = math.sqrt(a*a*st*st + b*b*ct*ct)
    rho = float(np.clip((a*a-b*b)*ct*st / (sx*sy), -0.9, 0.9))
    sx, sy = np.clip([sx, sy], 0.65, r / 2.2)
    p0 = [1.0, x-ix, y-iy, sx, sy, rho, 0., 0., 0.]
    shift = min(r/2, max(2.5, a))
    bounds = ([0.1, -shift, -shift, .35, .35, -.98, -1., -.15, -.15],
              [3.0, shift, shift, r/1.8, r/1.8, .98, 1., .15, .15])
    opt = least_squares(lambda p: _gaussian(p, px, py) - z, p0,
                        jac=lambda p: _gaussian_jacobian(p, px, py), bounds=bounds,
                        loss="soft_l1", f_scale=max(noise / amp, .03),
                        max_nfev=70, ftol=1e-5, xtol=1e-5, gtol=1e-5)
    if not opt.success or not np.isfinite(opt.x).all():
        return None
    p = opt.x
    residual = z - _gaussian(p, px, py)
    r2 = 1 - np.sum(residual**2) / max(np.sum((z - z.mean())**2), 1e-12)
    if r2 < .78 or math.hypot(p[1]-(x-ix), p[2]-(y-iy)) > shift * .85:
        return None
    cov = np.array([[p[3]**2, p[5]*p[3]*p[4]], [p[5]*p[3]*p[4], p[4]**2]])
    minor, major = np.sqrt(np.linalg.eigvalsh(cov))
    if minor < .6 or major > r / 2.8 or major / minor > 12:
        return None
    factor = 2 * math.sqrt(2 * math.log(2))
    fwhm = factor * math.sqrt(major * minor)
    ecc = math.sqrt(max(0, 1 - (minor / major)**2))
    # Empirical half-enclosed-flux radius. Signed background-subtracted flux
    # avoids the positive-noise bias of clipping all negative pixels to zero.
    rad = np.hypot(px-p[1], py-p[2])
    aperture = rad <= min(r*.85, major*3.5)
    rr = rad[aperture]
    flux = (z - p[6] - p[7]*px - p[8]*py)[aperture]
    order = np.argsort(rr)
    curve = np.maximum.accumulate(np.cumsum(flux[order]))
    total = float(np.sum(flux))
    hfr = float(np.interp(total/2, curve, rr[order])) if total > 0 else math.nan
    return dict(x=float(ix+p[1]), y=float(iy+p[2]), fwhm=float(fwhm),
                major=float(factor*major), minor=float(factor*minor),
                eccentricity=float(ecc), hfr=hfr, r2=float(r2))


def _spatial_order(objects, width, height):
    # Round-robin 4x4 regions: bright stars in one corner cannot monopolize sampling.
    bins = [[] for _ in range(16)]
    for i in np.argsort(objects["flux"])[::-1]:
        o = objects[i]
        cell = min(3, int(o["y"] * 4 / height)) * 4 + min(3, int(o["x"] * 4 / width))
        bins[cell].append(int(i))
    for n in range(max((len(b) for b in bins), default=0)):
        for b in bins:
            if n < len(b):
                yield b[n]


def measure(path: Path, config: Config | None = None, detail=False):
    config = config or Config()
    m, stars = Measurement(), []
    start = time.perf_counter()
    try:
        raw, header, green, scale, mode, saturation = read_image(path, config)
        m.mode = mode
        m.filter = str(header.get("FILTER", ""))
        m.exposure = str(header.get("EXPTIME", ""))
        m.binning = f"{header.get('XBINNING', '')}x{header.get('YBINNING', '')}"
        m.camera = str(header.get("INSTRUME", header.get("CAMERA", "")))
        if raw is None:
            m.status, m.note = "SKIP", "校准帧：跳过 dark/bias/flat"
            return (m, stars) if detail else m
        m.height, m.width = raw.shape
        det = detection_image(raw, green)
        invalid = ~np.isfinite(det)
        invalid_count = np.count_nonzero(invalid)
        if invalid_count / det.size > .1:
            raise ValueError("无效像素超过 10%，不能可靠测量")
        if invalid_count:
            det[invalid] = np.nanmedian(det[~invalid])
        mesh = max(16, min(64, min(det.shape)//4))
        background = sep.Background(det, mask=invalid, bw=mesh, bh=mesh)
        m.background, m.noise = float(background.globalback), float(background.globalrms)
        if not math.isfinite(m.noise) or m.noise <= 0:
            m.status, m.note = "REVIEW", "背景噪声为零或无有效信号，请人工检查"
            return (m, stars) if detail else m
        background.subfrom(det)
        rms = background.rms()
        np.maximum(rms, m.noise * .5, out=rms)
        objects = sep.extract(det, config.threshold, err=rms, mask=invalid,
                              minarea=5, deblend_cont=.01)
        m.detected = len(objects)
        if len(objects):
            # Query *all* sources, including ones not selected for fitting.
            coords = np.column_stack([objects['x'], objects['y']]) * scale + (scale-1)/2
            distances = (cKDTree(coords).query(coords, k=2)[0][:, 1]
                         if len(objects) > 1 else np.array([math.inf]))
            usable = ((objects['flag'] == 0) & (objects['b']*scale >= .55)
                      & (objects['a']*scale < 17) & (objects['peak'] > m.noise*8))
            subset = np.flatnonzero(usable)
            # Raw CFA noise is higher than the two-green-pixel detection average.
            raw_noise = m.noise * math.sqrt(2) if green is not None else m.noise
            attempted = 0
            for j in _spatial_order(objects[usable], det.shape[1], det.shape[0]):
                i = subset[j]
                o = objects[i]
                attempted += 1
                star = fit_star(raw, *coords[i], o['a']*scale, o['b']*scale,
                                o['theta'], distances[i], green, raw_noise, saturation)
                if star:
                    stars.append(star)
                if len(stars) >= config.max_stars or attempted >= config.max_stars*6:
                    break
        m.stars = len(stars)
        if stars:
            for field in ('fwhm', 'major', 'minor', 'eccentricity', 'hfr'):
                values = [s[field] for s in stars if math.isfinite(s[field])]
                setattr(m, field, float(np.median(values)) if values else None)
            m.fwhm_mad = float(np.median(np.abs(np.array([s['fwhm'] for s in stars]) - m.fwhm)))
        if len(stars) < config.min_stars:
            m.status = "REVIEW"
            m.note = f"有效星点仅 {len(stars)} 颗（至少 {config.min_stars}）；可能少星、云遮、严重虚焦或模型不适合"
        else:
            m.status = "OK"
            if m.fwhm_mad / m.fwhm > .3:
                m.note = "星点尺寸分散较大；检查像场或复杂背景"
    except MemoryError:
        raise
    except Exception as exc:
        m.status, m.note = "ERROR", f"{type(exc).__name__}: {exc}"
    finally:
        m.seconds = round(time.perf_counter() - start, 3)
    return (m, stars) if detail else m


def fingerprint(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(2**20), b''):
            h.update(chunk)
    return h.hexdigest()


def append_event(path: Path, event: dict):
    with path.open('a+b') as f:
        f.seek(0, 2)
        if f.tell():
            f.seek(-1, 2)
            if f.read(1) != b'\n':
                # A partial write from an interrupted run must not swallow the
                # next valid record when recovery parses the log line by line.
                f.write(b'\n')
        f.write((json.dumps(event, ensure_ascii=False) + '\n').encode('utf-8'))
        f.flush()
        os.fsync(f.fileno())


def safe_rename(source: Path, target: Path):
    if target.exists():
        raise FileExistsError(f"目标文件已存在：{target.name}")
    if len(target.name.encode('utf-16-le')) // 2 > 255:
        raise OSError("加前缀后文件名超过 255 字符，保留原名")
    if os.name == 'nt':
        # Windows rename fails if a destination appears during the race window.
        source.rename(target)
    else:
        # Atomic no-overwrite behavior on POSIX as well.
        os.link(source, target)
        source.unlink()


@contextmanager
def directory_lock(folder: Path):
    # OS lock is released even if the console is closed or the process crashes.
    lock = folder / '.fits_quality.lock'
    f = lock.open('a+b')
    f.seek(0, 2)
    if f.tell() == 0:
        f.write(b'0')
        f.flush()
    f.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise RuntimeError("此文件夹已有另一个星点筛选程序在运行")
    try:
        yield
    finally:
        f.close()


CSV_FIELDS = ['original_name', 'current_name', 'proposed_name', 'action'] + list(Measurement.__dataclass_fields__)
CSV_LABELS = dict(zip(CSV_FIELDS, [
    '原文件名', '当前文件名', '计划文件名', '文件操作', '测量状态',
    'FWHM_像素', '长轴FWHM_像素', '短轴FWHM_像素', '离心率E', '半光通量半径HFR_像素',
    '有效测量星数N', '检测候选总数', 'FWHM绝对中位差_像素', '背景值', '背景噪声',
    '测量通道', '宽度', '高度', '滤镜', '曝光秒', '像素合并', '相机', '备注', '耗时秒'
]))


def deferred_measurement(reason):
    return None, Measurement(status='DEFERRED', note=reason)


def measure_file(path, config):
    try:
        before = path.stat()
        m = measure(path, config)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            return deferred_measurement('文件在测量期间发生变化，请等拍摄/复制完成后重新运行')
        return before, m
    except MemoryError:
        return deferred_measurement('可用内存不足，保留原名；关闭其他程序或用单进程兼容模式重试')
    except OSError as exc:
        return deferred_measurement(f'文件不可访问，保留原名：{exc}')


def estimated_peak(files, cancel=None, *, cfa="auto"):
    # Budget for the interpreter, input arrays, detection buffers and SEP workspaces.
    # Inspect headers only, including the logical (decompressed) image dimensions.
    peak = 256 * MIB
    for path in files:
        check_cancel(cancel)
        try:
            with fits.open(path, mode='readonly', memmap=False, lazy_load_hdus=True) as hdus:
                pixels = 0
                bytes_per_pixel = 80
                for hdu in hdus:
                    if isinstance(hdu, (fits.PrimaryHDU, fits.ImageHDU, fits.CompImageHDU)):
                        header = hdu.header
                        dims = [int(header.get(f'NAXIS{i}', 0))
                                for i in range(1, int(header.get('NAXIS', 0)) + 1)]
                        if len(dims) >= 2:
                            pixels = math.prod(dims)
                            # Uncompressed 16-bit Bayer frames use quarter-resolution
                            # detection buffers. Keep the wider budget for other inputs.
                            if (hdu is hdus[0] and len(dims) == 2
                                    and header.get("BITPIX") == 16
                                    and not path.name.lower().endswith((".gz", ".fz"))
                                    and bayer_pattern(header, cfa) in BAYER_PATTERNS):
                                bytes_per_pixel = 40
                            # Same first image as read_image; do not scan through
                            # a gzip payload just to look for a subsequent HDU.
                            break
                peak = max(peak, 256*MIB + pixels*bytes_per_pixel)
        except Exception:
            # Unknown/invalid headers must not lead to optimistic concurrency.
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            peak = max(peak, 2*1024*MIB, size*40)
    return peak


def analyze_folder(folder: Path, config: Config, preview=False, output: Path | None = None,
                   log=print, workers=1, *, profile='balanced', memory_fraction=.5,
                   cancel=None, progress=None, plan_callback=None):
    started = time.perf_counter()
    check_cancel(cancel)
    files = sorted((p for p in folder.iterdir() if is_fits(p)), key=lambda p: p.name.casefold())
    if not files:
        log("此文件夹没有 FITS 单帧。请把程序放到素材所在文件夹，或把素材文件夹拖到程序上。")
        return None, []
    memory = available_memory()
    cpus = available_cpus()
    peak = estimated_peak(files, cancel=cancel, cfa=config.cfa)
    count = worker_limit(len(files), workers, peak, cpus=cpus, memory=memory,
                         profile=profile, memory_fraction=memory_fraction)
    check_cancel(cancel)
    if plan_callback is not None:
        plan_callback(dict(workers=count, cpus=cpus, available_memory=memory,
                           peak_bytes=peak, profile=profile, memory_fraction=memory_fraction))
    requested = str(workers) if workers else {'balanced': '自动均衡', 'performance': '充分利用', 'custom': '自定义自动'}[profile]
    log(f'CPU 测量并发：{count}；请求：{requested}；可用逻辑处理器：{cpus}；'
        f'可用内存预算：{memory_fraction:.0%}。实际并发受图片数、处理器和内存估计限制。')
    if memory is None:
        log('无法读取可用内存，已采用单进程兼容模式。')
    report_dir = output or folder / 'FITS质量报告'
    report_dir.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    report = report_dir / f'{"预览" if preview else "星点指标"}_{run_id}.csv'
    journal = folder / '.fits_quality_history.jsonl'
    rows = []
    jobs = ordered_jobs(files, config, count, measure_file, deferred_measurement, log, cancel=cancel)
    with closing(jobs), report.open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=[CSV_LABELS[k] for k in CSV_FIELDS])
        writer.writeheader()
        for i, (path, (before, m)) in enumerate(jobs, 1):
            check_cancel(cancel)
            log(f"[{i}/{len(files)}] {path.name}")
            check_cancel(cancel)
            target_name = make_name(path.name, m)
            row = dict(original_name=original_name(path.name), current_name=path.name,
                       proposed_name=target_name, action='preview' if preview else 'unchanged', **asdict(m))
            if m.status == 'SKIP':
                row['action'] = 'skip'
            elif m.status == 'DEFERRED':
                row['action'] = 'deferred'
            elif not preview and path.name != target_name:
                try:
                    check_cancel(cancel)
                    after = path.stat()
                    if before is None or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        raise RuntimeError("文件在测量期间发生变化，请等拍摄/复制完成后再运行")
                    if (folder / target_name).exists():
                        raise FileExistsError(f'目标文件已存在：{target_name}')
                    event = dict(event='rename', run=run_id, source=path.name,
                                 target=target_name, original=original_name(path.name),
                                 size=after.st_size, sha256=fingerprint(path))
                    checked = path.stat()
                    if (before.st_size, before.st_mtime_ns) != (checked.st_size, checked.st_mtime_ns):
                        raise RuntimeError('文件在校验期间发生变化，保留原名')
                    check_cancel(cancel)
                    # Write-ahead record: closing the window between rename and logging
                    # cannot lose the restoration mapping. Undo verifies hash and path.
                    append_event(journal, event)
                    check_cancel(cancel)
                    safe_rename(path, folder / target_name)
                    row['action'], row['current_name'] = 'renamed', target_name
                except ProcessingCancelled:
                    raise
                except Exception as exc:
                    row['action'] = 'rename_failed'
                    row['note'] = (row['note'] + '; ' + str(exc)).strip('; ')
            csv_row = {}
            for k, v in row.items():
                if isinstance(v, float):
                    v = round(v, 5)
                elif isinstance(v, str) and v.startswith(('=', '+', '-', '@')):
                    v = "'" + v  # Keep filenames/header strings from becoming Excel formulas.
                csv_row[CSV_LABELS[k]] = v
            writer.writerow(csv_row)
            f.flush()
            rows.append(row)
            if progress is not None:
                progress(i, len(files), row)
            if m.fwhm is not None:
                log(f"  {m.status}  FWHM={m.fwhm:.2f}px  E={m.eccentricity:.2f}  星点={m.stars}  {row['action']}")
            else:
                log(f"  {m.status}  {row['note']}")
    check_cancel(cancel)
    log(f"报告已保存：{report}\n本次总耗时：{time.perf_counter()-started:.2f} 秒（并行单帧耗时不可相加）。")
    return report, rows


def _safe_basename(name):
    return (isinstance(name, str) and name not in ('', '.', '..')
            and '/' not in name and '\\' not in name and ':' not in name
            and Path(name).name == name)


def undo_folder(folder: Path, log=print):
    journal = folder / '.fits_quality_history.jsonl'
    if not journal.exists():
        log("未找到改名记录 .fits_quality_history.jsonl，未改动文件。")
        return 0, 0
    events = []
    for line in journal.read_text(encoding='utf-8').splitlines():
        try:
            e = json.loads(line)
            if e.get('event') == 'rename':
                events.append(e)
        except (ValueError, AttributeError):
            log("已忽略一行不完整的历史记录。")
    restored, failures, seen = 0, 0, set()
    for e in reversed(events):
        source_name, target_name = e.get('target'), e.get('original')
        if not _safe_basename(source_name) or not _safe_basename(target_name):
            failures += 1
            continue
        if source_name in seen:
            continue
        seen.add(source_name)
        source, target = folder / source_name, folder / target_name
        if source == target or not source.exists():
            continue
        try:
            if source.is_symlink():
                raise RuntimeError('不恢复符号链接')
            if source.stat().st_size != e['size'] or fingerprint(source) != e['sha256']:
                raise RuntimeError('文件内容已改变，与改名记录不符')
            safe_rename(source, target)
            restored += 1
            log(f"已恢复：{target_name}")
        except Exception as exc:
            failures += 1
            log(f"未恢复 {source_name}：{exc}")
    log(f"恢复完成：{restored} 个；冲突或异常：{failures} 个。")
    return restored, failures


def main(argv=None):
    parser = argparse.ArgumentParser(description='FITS 星点筛选器：测量并添加可排序前缀；不改图像内容。')
    default_folder = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
    parser.add_argument('folder', nargs='?', type=Path, default=default_folder, help='默认扫描程序所在目录；不含子目录')
    parser.add_argument('--preview', action='store_true', help='只生成 CSV，不改名')
    parser.add_argument('--workers', type=int, default=0, help='CPU 并发数：0 按性能模式自动选择，1 单进程；受处理器及内存限制')
    parser.add_argument('--performance', choices=['balanced', 'performance', 'custom'], default='balanced',
                        help='性能模式：balanced 自动均衡，performance 使用更多核心，custom 自定义')
    parser.add_argument('--memory-percent', type=int, default=50, help='可用内存预算百分比，20–80，默认 50；不是硬性内存上限')
    parser.add_argument('--undo', action='store_true', help='恢复本目录有记录的原文件名')
    parser.add_argument('--output', type=Path, help='报告保存目录（改名记录仍在素材目录）')
    parser.add_argument('--threshold', type=float, default=5., help='检测信噪阈值，默认 5')
    parser.add_argument('--max-stars', type=int, default=200, help='每帧最多拟合星数，默认 200')
    parser.add_argument('--min-stars', type=int, default=10, help='有效测量至少星数，默认 10')
    parser.add_argument('--saturation', type=float, help='手动指定饱和值（缩放后的 FITS 数据单位）')
    parser.add_argument('--cfa', choices=['auto', 'none', 'RGGB', 'BGGR', 'GRBG', 'GBRG'], default='auto')
    parser.add_argument('--no-pause', action='store_true', help='结束后直接退出，便于批处理')
    parser.add_argument('--version', action='version', version=VERSION)
    args = parser.parse_args(argv)
    if args.workers < 0:
        parser.error('workers 必须为 0（自动）或正整数')
    if not 20 <= args.memory_percent <= 80:
        parser.error('memory-percent 须介于 20 和 80')
    if not math.isfinite(args.threshold) or args.threshold <= 0 or args.min_stars < 3 or not args.min_stars <= args.max_stars <= 5000:
        parser.error('需要 threshold > 0，3 <= min-stars <= max-stars <= 5000')
    if args.saturation is not None and (not math.isfinite(args.saturation) or args.saturation <= 0):
        parser.error('saturation 必须为有限正数')
    code = 0
    print(f"FITS 星点筛选器 v{VERSION}\n目录：{args.folder.resolve()}\n", flush=True)
    print('F = 星点大小（像素，越小越紧）；E = 离心率（越小越圆）；N = 有效测量星数。', flush=True)
    print('只比较同设备、采样、滤镜和相近曝光的素材。REVIEW / ERROR 需人工查看。\n', flush=True)
    try:
        folder = args.folder.resolve(strict=True)
        if not folder.is_dir():
            raise ValueError('请指定文件夹，而不是单个文件')
        with directory_lock(folder):
            if args.undo:
                _, failures = undo_folder(folder)
                code = 1 if failures else 0
            else:
                config = Config(args.threshold, args.max_stars, args.min_stars, args.saturation, args.cfa)
                _, rows = analyze_folder(folder, config, args.preview, args.output, workers=args.workers,
                                         profile=args.performance, memory_fraction=args.memory_percent / 100)
                print(f"\n完成：共 {len(rows)} 张，可靠测量 {sum(r['status']=='OK' for r in rows)} 张，"
                      f"待检查 {sum(r['status'] in ('REVIEW','ERROR') for r in rows)} 张，"
                      f"保留原名待重试 {sum(r['status']=='DEFERRED' for r in rows)} 张。")
                if any(r['action'] == 'rename_failed' or r['status'] in ('ERROR', 'DEFERRED') for r in rows):
                    code = 1
    except (KeyboardInterrupt, ProcessingCancelled):
        print('\n已停止。此前完成的改名可用“恢复原文件名”撤销。')
        code = 130
    except Exception as exc:
        print(f'运行失败：{exc}')
        code = 1
    if not args.no_pause:
        try:
            input('\n按回车关闭窗口……')
        except (EOFError, KeyboardInterrupt):
            pass
    return code


if __name__ == '__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    sys.exit(main())
