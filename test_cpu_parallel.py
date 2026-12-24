"""Real Windows spawn, deterministic measurements and failure containment."""
from dataclasses import asdict
from pathlib import Path
import multiprocessing as mp
import os
import threading
import time

import pytest
import cpu_parallel as cpu
import fits_quality as fq
from test_fits_quality import save, star_field


def echo_job(value, config):
    return value


def crash_job(value, config):
    if value == 0:
        os._exit(23)
    time.sleep(.2)
    return value


def slow_job(value, config):
    if value:
        time.sleep(30)
    return value


def deferred(reason):
    return ('deferred', reason)


def refill_probe(value, marker):
    if value == 0:
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        return marker.exists()
    if value == 2:
        marker.write_text('scheduled')
    return value


@pytest.mark.parametrize('count,requested,cpus,ram,peak,expected', [
    (28,0,20,32*1024,1024,8), (28,0,4,8192,1024,2),
    (28,0,1,8192,1024,1), (28,0,20,2048,1024,1),
    (28,0,20,None,1024,1), (2,0,20,32768,1024,2),
    (28,1,20,32768,1024,1), (28,100,20,32768,1024,15),
    (28,8,20,8192,2048,1),
])
def test_resource_limits(count, requested, cpus, ram, peak, expected):
    assert cpu.worker_limit(count, requested, peak*cpu.MIB, cpus=cpus,
                            memory=None if ram is None else ram*cpu.MIB) == expected


def test_unknown_cpu_and_invalid_request(monkeypatch):
    monkeypatch.setattr(cpu, 'available_cpus', lambda: 1)
    assert cpu.worker_limit(20, 0, 1, memory=32*1024*cpu.MIB) == 1
    with pytest.raises(ValueError):
        cpu.worker_limit(2, -1, 1)


def test_parallel_exact_results_rename_restore(tmp_path):
    for i in range(4):
        save(tmp_path/f'测试 {i}.fits', star_field(sx=1.5+i*.4))
    hashes = {p.name: fq.fingerprint(p) for p in tmp_path.glob('*.fits')}
    _, serial = fq.analyze_folder(tmp_path, fq.Config(max_stars=20), preview=True, workers=1, log=lambda s: None)
    _, parallel = fq.analyze_folder(tmp_path, fq.Config(max_stars=20), workers=2, log=lambda s: None)
    fields = set(fq.Measurement.__dataclass_fields__) - {'seconds'}
    for a,b in zip(serial, parallel):
        assert {k:a[k] for k in fields} == {k:b[k] for k in fields}
        assert a['proposed_name'] == b['proposed_name']
        assert b['action'] == 'renamed'
    fq.analyze_folder(tmp_path, fq.Config(max_stars=20), workers=2, log=lambda s: None)
    assert len(list(tmp_path.glob('FQ_*.fits'))) == 4
    assert fq.undo_folder(tmp_path, log=lambda s: None) == (4,0)
    assert {p.name: fq.fingerprint(p) for p in tmp_path.glob('*.fits')} == hashes


def test_pool_start_failure_falls_back(monkeypatch):
    def unavailable(**kwargs):
        raise OSError('process creation denied')
    monkeypatch.setattr(cpu, 'ProcessPoolExecutor', unavailable)
    logs = []
    assert list(cpu.ordered_jobs([1,2,3], None, 2, echo_job, deferred, logs.append)) == [(1,1),(2,2),(3,3)]
    assert '单进程' in logs[0]


def test_worker_native_crash_preserves_uncertain_files():
    results = list(cpu.ordered_jobs([0,1,2,3], None, 2, crash_job, deferred, lambda s: None))
    assert [p for p,r in results] == [0,1,2,3]
    assert results[0][1][0] == 'deferred'
    assert results[-2:] == [(2,2),(3,3)]
    assert not mp.active_children()


def test_cancel_terminates_running_workers():
    started = time.perf_counter()
    iterator = cpu.ordered_jobs([0,1], None, 2, slow_job, deferred, lambda s: None)
    assert next(iterator) == (0,0)
    iterator.close()
    assert time.perf_counter()-started < 15
    assert not mp.active_children()


@pytest.mark.skipif(os.name != 'nt', reason='Windows portable release lifecycle')
def test_workers_exit_when_parent_is_killed(tmp_path):
    import ctypes
    from ctypes import wintypes
    import subprocess
    import sys
    probe = tmp_path/'parent_probe.py'
    probe.write_text('''from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp
import os
from cpu_parallel import _initialize_worker
if __name__ == '__main__':
    pool = ProcessPoolExecutor(max_workers=2, mp_context=mp.get_context('spawn'), initializer=_initialize_worker)
    print(pool.submit(os.getpid).result(), flush=True)
    input()
''', encoding='utf-8')
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent))
    parent = subprocess.Popen([sys.executable, str(probe)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = None
    try:
        pid = int(parent.stdout.readline().strip())
        handle = kernel.OpenProcess(0x00100000, False, pid)
        assert handle
        parent.kill()
        parent.wait(timeout=5)
        assert kernel.WaitForSingleObject(handle, 10000) == 0
    finally:
        if parent.poll() is None:
            parent.kill()
        parent.communicate(timeout=5)
        if handle:
            kernel.CloseHandle(handle)


def test_keyboard_interrupt_during_report_stops_workers(tmp_path):
    for i in range(3):
        save(tmp_path/f'cancel{i}.fits', star_field())
    def interrupt(message):
        if message.startswith('[1/'):
            raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        fq.analyze_folder(tmp_path, fq.Config(max_stars=10), workers=2, log=interrupt)
    assert not mp.active_children()
    assert len(list(tmp_path.glob('cancel*.fits'))) == 3
    assert not (tmp_path/'.fits_quality_history.jsonl').exists()


def test_resource_failure_not_renamed(tmp_path, monkeypatch):
    path = save(tmp_path/'good.fits', star_field())
    digest = fq.fingerprint(path)
    def no_memory(*args):
        raise MemoryError()
    monkeypatch.setattr(fq, 'measure', no_memory)
    _, rows = fq.analyze_folder(tmp_path, fq.Config(), workers=1, log=lambda s: None)
    assert rows[0]['status'] == 'DEFERRED' and rows[0]['action'] == 'deferred'
    assert fq.fingerprint(path) == digest
    assert not (tmp_path/'.fits_quality_history.jsonl').exists()


def test_changed_input_deferred(tmp_path, monkeypatch):
    path = save(tmp_path/'changing.fits', star_field())
    def change_file(p, config):
        with p.open('ab') as f:
            f.write(b' ')
        return fq.Measurement(status='OK', fwhm=3, eccentricity=.2, stars=20)
    monkeypatch.setattr(fq, 'measure', change_file)
    before, measurement = fq.measure_file(path, fq.Config())
    assert before is None and measurement.status == 'DEFERRED'


def test_header_memory_estimate_compressed_and_rgb(tmp_path):
    from astropy.io import fits
    import numpy as np
    data = star_field()
    mono = save(tmp_path/'mono.fits', data)
    comp = tmp_path/'compressed.fits.fz'
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(data)]).writeto(comp)
    rgb = save(tmp_path/'rgb.fits', np.stack([data]*3))
    assert fq.estimated_peak([mono]) == fq.estimated_peak([comp])
    assert fq.estimated_peak([rgb]) > fq.estimated_peak([mono])


def test_bayer_memory_estimate_keeps_larger_budget_for_other_paths(tmp_path):
    from astropy.io import fits
    import numpy as np
    data = star_field().astype(np.uint16)
    header = fits.Header({'BAYERPAT': 'RGGB'})
    bayer = tmp_path / 'bayer.fits'
    fits.PrimaryHDU(data, header=header).writeto(bayer)
    compressed = tmp_path / 'bayer.fits.fz'
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(data, header=header)]).writeto(compressed)
    assert fq.estimated_peak([bayer]) == 256*cpu.MIB + 40*data.size
    assert fq.estimated_peak([bayer], cfa='none') == 256*cpu.MIB + 80*data.size
    assert fq.estimated_peak([bayer, compressed]) == 256*cpu.MIB + 80*data.size


@pytest.mark.parametrize('profile,requested,ram_fraction,expected', [
    ('balanced', 0, .5, 8),
    ('performance', 0, .5, 24),
    ('custom', 18, .5, 18),
    ('balanced', 18, .5, 18),
    ('performance', 0, .2, 12),
])
def test_performance_profiles_allow_more_workers(profile, requested, ram_fraction, expected):
    assert cpu.worker_limit(40, requested, 1024*cpu.MIB, cpus=24,
                            memory=64*1024*cpu.MIB, profile=profile,
                            memory_fraction=ram_fraction) == expected


@pytest.mark.parametrize('fraction', [.1, .81, float('nan'), float('inf')])
def test_bad_memory_budget_rejected(fraction):
    with pytest.raises(ValueError):
        cpu.worker_limit(40, 20, cpu.MIB, memory_fraction=fraction)


def test_manual_cpu_request_respects_small_computer():
    assert cpu.worker_limit(40, 30, cpu.MIB, cpus=4,
                            memory=32*1024*cpu.MIB, profile='custom') == 4
    assert cpu.worker_limit(40, 30, cpu.MIB, cpus=32,
                            memory=None, profile='custom') == 1
    assert cpu.available_cpus() >= 1


def test_event_cancel_terminates_blocked_worker():
    cancel = threading.Event()
    iterator = cpu.ordered_jobs([0, 1], None, 2, slow_job, deferred,
                                lambda s: None, cancel=cancel)
    assert next(iterator) == (0, 0)
    timer = threading.Timer(.5, cancel.set)
    started = time.perf_counter()
    timer.start()
    try:
        with pytest.raises(cpu.ProcessingCancelled):
            next(iterator)
        assert time.perf_counter() - started < 10
        assert not mp.active_children()
    finally:
        timer.cancel()
        iterator.close()


def test_cancel_during_serial_measurement_preserves_original(tmp_path, monkeypatch):
    path = save(tmp_path/'cancelled.fits', star_field())
    cancel = threading.Event()
    def finish_and_cancel(p, config):
        cancel.set()
        return fq.Measurement(status='OK', fwhm=3, eccentricity=.2, stars=20)
    monkeypatch.setattr(fq, 'measure', finish_and_cancel)
    with pytest.raises(cpu.ProcessingCancelled):
        fq.analyze_folder(tmp_path, fq.Config(), workers=1, cancel=cancel, log=lambda s: None)
    assert path.exists()
    assert not (tmp_path/'.fits_quality_history.jsonl').exists()


def test_cancel_after_hash_prevents_rename(tmp_path, monkeypatch):
    path = save(tmp_path/'cancelled.fits', star_field())
    cancel = threading.Event()
    monkeypatch.setattr(fq, 'measure', lambda p, c: fq.Measurement(
        status='OK', fwhm=3, eccentricity=.2, stars=20))
    real_fingerprint = fq.fingerprint
    def hash_and_cancel(p):
        value = real_fingerprint(p)
        cancel.set()
        return value
    monkeypatch.setattr(fq, 'fingerprint', hash_and_cancel)
    with pytest.raises(cpu.ProcessingCancelled):
        fq.analyze_folder(tmp_path, fq.Config(), workers=1, cancel=cancel, log=lambda s: None)
    assert path.exists()
    assert not (tmp_path/'.fits_quality_history.jsonl').exists()


def test_progress_matches_written_rows_and_actual_plan(tmp_path, monkeypatch):
    for i in range(2):
        save(tmp_path/f'progress{i}.fits', star_field())
    monkeypatch.setattr(fq, 'measure', lambda p, c: fq.Measurement(
        status='OK', fwhm=3, eccentricity=.2, stars=20))
    plans, progress = [], []
    report, rows = fq.analyze_folder(tmp_path, fq.Config(), preview=True, workers=1,
                                    progress=lambda i, total, row: progress.append((i, total, row)),
                                    plan_callback=plans.append, log=lambda s: None)
    assert report.exists()
    assert [(i, total) for i, total, row in progress] == [(1, 2), (2, 2)]
    assert [row for i, total, row in progress] == rows
    assert plans[0]['workers'] == 1
    assert plans[0]['cpus'] >= 1 and plans[0]['peak_bytes'] >= 256*cpu.MIB


def test_cancel_before_headers_has_no_side_effects(tmp_path):
    save(tmp_path/'untouched.fits', star_field())
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(cpu.ProcessingCancelled):
        fq.analyze_folder(tmp_path, fq.Config(), cancel=cancel, log=lambda s: None)
    assert sorted(p.name for p in tmp_path.iterdir()) == ['untouched.fits']


def test_cli_bad_memory_budget_rejected():
    with pytest.raises(SystemExit) as exc:
        fq.main(['--memory-percent', '95', '--no-pause'])
    assert exc.value.code == 2


def test_idle_workers_refilled_while_first_frame_is_slow(tmp_path):
    result = list(cpu.ordered_jobs([0, 1, 2], tmp_path/'scheduled', 2,
                                   refill_probe, deferred, lambda s: None))
    assert result == [(0, True), (1, 1), (2, 2)]
