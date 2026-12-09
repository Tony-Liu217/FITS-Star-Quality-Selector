"""Bounded spawn workers; image data never crosses a process boundary."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, TimeoutError, wait, FIRST_COMPLETED
import multiprocessing as mp
import math
import os
import signal
import threading
import time

MIB = 1024 ** 2


class ProcessingCancelled(Exception):
    """A requested stop, distinct from a faulty image or process crash."""


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise ProcessingCancelled('已停止；此前完成的操作仍可恢复。')


def available_memory():
    try:
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [('length', wintypes.DWORD), ('load', wintypes.DWORD)] + [
                    (name, ctypes.c_ulonglong) for name in
                    ('total_phys', 'avail_phys', 'total_page', 'avail_page',
                     'total_virtual', 'avail_virtual', 'avail_extended')]

            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.avail_phys
        else:
            return os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
    except (AttributeError, OSError, ValueError):
        pass
    return None


def available_cpus():
    if os.name == 'nt':
        try:
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            kernel.GetProcessAffinityMask.argtypes = [wintypes.HANDLE,
                                                     ctypes.POINTER(ctypes.c_size_t),
                                                     ctypes.POINTER(ctypes.c_size_t)]
            kernel.GetProcessAffinityMask.restype = wintypes.BOOL
            process_mask, system_mask = ctypes.c_size_t(), ctypes.c_size_t()
            if kernel.GetProcessAffinityMask(kernel.GetCurrentProcess(),
                                             ctypes.byref(process_mask), ctypes.byref(system_mask)):
                allowed = int(process_mask.value).bit_count()
                if allowed:
                    return allowed
        except (AttributeError, OSError, ValueError):
            pass
    try:
        return len(os.sched_getaffinity(0)) or 1
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def worker_limit(count, requested, peak_bytes, *, cpus=None, memory=None,
                 profile='balanced', memory_fraction=.5):
    """Bound concurrency by usable CPUs, frame count and a RAM estimate.

    Balanced automatic mode retains the original half-CPU/eight-worker limit.
    Performance mode and explicit requests can use all usable logical CPUs.
    The budget is a fraction of currently available RAM, less 512 MiB for the
    parent. This is a scheduling estimate, not an operating-system memory cap.
    """
    if requested < 0:
        raise ValueError('workers 必须为 0（自动）或正整数')
    if profile not in ('balanced', 'performance', 'custom'):
        raise ValueError('未知性能模式')
    if not math.isfinite(memory_fraction) or not .2 <= memory_fraction <= .8:
        raise ValueError('可用内存预算比例须介于 20% 和 80%')
    cpus = max(1, cpus if cpus is not None else available_cpus())
    cpu_limit = min(8, max(1, cpus // 2)) if requested == 0 and profile == 'balanced' else cpus
    wanted = requested or cpu_limit
    ram_limit = 1 if memory is None else max(1, int((memory * memory_fraction - 512*MIB) // max(peak_bytes, 256*MIB)))
    # Windows ProcessPoolExecutor supports at most 61 workers (handle limit).
    platform_limit = 61 if os.name == 'nt' else cpus
    return max(1, min(count, wanted, cpu_limit, ram_limit, platform_limit))


def _initialize_worker():
    # Parent owns cancellation. Closing its console also ends these workers.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    parent = mp.parent_process()
    if parent is not None:
        def watch_parent():
            parent.join()
            os._exit(1)
        threading.Thread(target=watch_parent, daemon=True).start()


def _ready():
    return True


def stop_pool(pool, abort=False):
    # Python 3.10 has no public terminate_workers(); snapshot owned processes
    # before shutdown clears the registry. Never terminate unrelated processes.
    processes = list((getattr(pool, '_processes', None) or {}).values())
    if abort:
        for process in processes:
            if process.is_alive():
                process.terminate()
        for process in processes:
            process.join(timeout=2)
            if process.is_alive():
                process.kill()
    pool.shutdown(wait=True, cancel_futures=True)


def ordered_jobs(files, config, workers, job, deferred, log=print, cancel=None):
    """At most workers images are in flight; yield in stable filename order.

    Startup failure falls back to serial. After a native worker crash, uncertain
    in-flight files are deferred, never retried inside the parent or renamed.
    Remaining unsubmitted files use serial mode. A rerun can retry deferred files.
    """
    pool = None
    next_submit = 0
    pending = {}
    ready_results = {}
    completed = False
    try:
        check_cancel(cancel)
        if workers > 1:
            try:
                pool = ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context('spawn'),
                                           initializer=_initialize_worker)
                ready = pool.submit(_ready)
                deadline = time.monotonic() + 30
                while True:
                    check_cancel(cancel)
                    try:
                        ready.result(timeout=.25)
                        break
                    except TimeoutError:
                        if time.monotonic() >= deadline:
                            raise
            except ProcessingCancelled:
                raise
            except Exception as exc:
                log(f'并行启动不可用，自动改用单进程：{type(exc).__name__}: {exc}')
                if pool is not None:
                    stop_pool(pool, abort=True)
                    pool = None
        for index, path in enumerate(files):
            check_cancel(cancel)
            if pool is None:
                result = job(path, config)
                check_cancel(cancel)
                yield path, result
                continue
            try:
                next_log = time.monotonic() + 10
                while index not in ready_results:
                    check_cancel(cancel)
                    while next_submit < len(files) and len(pending) < workers:
                        pending[next_submit] = pool.submit(job, files[next_submit], config)
                        next_submit += 1
                    wait(tuple(pending.values()), timeout=.25, return_when=FIRST_COMPLETED)
                    for completed_index, future in list(pending.items()):
                        if future.done():
                            ready_results[completed_index] = future.result()
                            del pending[completed_index]
                    # Refill freed workers even if an earlier frame is slow.
                    # Only small measurement summaries wait for ordered output;
                    # no image arrays leave a worker or accumulate here.
                    while next_submit < len(files) and len(pending) < workers:
                        check_cancel(cancel)
                        pending[next_submit] = pool.submit(job, files[next_submit], config)
                        next_submit += 1
                    if index not in ready_results and time.monotonic() >= next_log:
                        log(f'正在测量 [{index+1}/{len(files)}] {getattr(path, "name", path)} …')
                        next_log = time.monotonic() + 10
                result = ready_results.pop(index)
            except ProcessingCancelled:
                raise
            except Exception as exc:
                reason = f'并行任务异常（{type(exc).__name__}）；未完成文件保留原名，请重新运行'
                log(reason)
                # Keep already finished measurements; do not label a pool failure
                # as an image defect. No unfinished image is renamed.
                recovered = dict(ready_results)
                for i, future in pending.items():
                    if future.done():
                        try:
                            recovered[i] = future.result()
                        except Exception:
                            pass
                stop_pool(pool, abort=True)
                pool = None
                for i in range(index, next_submit):
                    check_cancel(cancel)
                    yield files[i], recovered[i] if i in recovered else deferred(reason)
                # Resume through a separate iterator to avoid yielding deferred
                # indices twice when the outer for loop advances.
                for remaining in files[next_submit:]:
                    check_cancel(cancel)
                    result = job(remaining, config)
                    check_cancel(cancel)
                    yield remaining, result
                return
            check_cancel(cancel)
            yield path, result
        completed = True
    finally:
        if pool is not None:
            stop_pool(pool, abort=not completed)
