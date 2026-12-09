"""GUI-independent workflow and portable preferences."""
from __future__ import annotations

from dataclasses import asdict
import json
import os
from pathlib import Path

from classification import Rule, SortSettings, plan_sort, execute_plan, undo_sort, validate_settings
from cpu_parallel import ProcessingCancelled
from fits_quality import Config, analyze_folder, directory_lock, undo_folder


def default_rules():
    return [Rule('E', .8, 1, False, True, '离心率_大于0.80', auto_folder=True),
            Rule('E', .6, .8, True, True, '离心率_0.60至0.80', auto_folder=True),
            Rule('N', None, 100, True, False, 'N_小于100', auto_folder=True),
            Rule('N', 100, 190, True, True, 'N_100至190', auto_folder=True)]


def settings_path():
    base = Path(os.environ.get('LOCALAPPDATA') or Path.home())
    return base / 'FITSStarSelector' / 'settings.json'


def load_preferences(path=None):
    try:
        value = json.loads((path or settings_path()).read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_preferences(value, path=None):
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'settings.{os.getpid()}.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def restore_sort_settings(value):
    try:
        # Old dialogs saved default names independently from their thresholds.
        # Promote those recognizable defaults to automatic naming, including
        # when the thresholds have changed; preserve genuine custom names.
        legacy_names = {
            'E': {'离心率_大于0.80', '离心率_0.60至0.80'},
            'N': {'N_小于100', 'N_100至190'},
        }
        rules = []
        for old in value.get('rules', []):
            row = dict(old)
            if 'auto_folder' not in row:
                metric = str(row.get('metric', '')).upper()
                folder = row.get('folder', '')
                row['auto_folder'] = not folder or folder in legacy_names.get(metric, set())
            rules.append(Rule(**row))
        settings = SortSettings(rules, bool(value.get('temperature', False)),
                                float(value.get('temperature_step', 0)),
                                mode=value.get('mode', 'priority'))
        validate_settings(settings)
        return settings
    except (TypeError, ValueError, KeyError):
        return SortSettings(default_rules())


def run_workflow(task, folder, config, performance, settings, *, auto_sort=False,
                 emit=lambda kind, value: None, cancel=None):
    """All file operations share the original directory lock; UI stays on main thread."""
    folder = Path(folder).resolve(strict=True)
    if not folder.is_dir():
        raise ValueError('请选择照片所在的文件夹')
    stopped = cancel.is_set if cancel is not None else lambda: False
    log = lambda text: emit('log', text)
    progress = lambda done, total: emit('progress', (done, total))
    # Emit immutable outcome snapshots: queued preview objects remain a plan,
    # while each result updates its corresponding GUI row to the actual state.
    result = lambda item, action, reason: emit('sort_item', (str(item.source), action, reason))
    with directory_lock(folder):
        if stopped():
            raise ProcessingCancelled()
        if task in ('analyze', 'preview'):
            if task == 'analyze' and auto_sort:
                validate_settings(settings)
            report, rows = analyze_folder(
                folder, config, preview=task == 'preview', log=log,
                cancel=cancel,
                progress=lambda done, total, row: (emit('row', row), progress(done, total)),
                plan_callback=lambda info: emit('resources', info), **performance)
            if report:
                emit('report', str(report))
            emit('analysis_done', {'total': len(rows), 'ok': sum(r['status'] == 'OK' for r in rows),
                                  'review': sum(r['status'] in ('REVIEW', 'ERROR') for r in rows),
                                  'failed': sum(r['action'] == 'rename_failed' or r['status'] == 'DEFERRED' for r in rows)})
            if task != 'analyze' or not auto_sort or not rows:
                return
            if stopped():
                raise ProcessingCancelled()
            emit('phase', '分析完成，正在分类')
            # Only successfully measured and labelled files from THIS run may be
            # auto-sorted. Old prefixes on failed/deferred files are not evidence.
            eligible = {r['current_name'] for r in rows
                        if r['status'] == 'OK' and r['action'] in ('renamed', 'unchanged')}
            plan = [item for item in plan_sort(folder, settings) if item.source.name in eligible]
            emit('sort_plan', plan)
            summary = execute_plan(folder, plan, log=log, cancel=stopped, progress=progress,
                                   result_callback=result)
            emit('sort_done', summary)
        elif task in ('sort_preview', 'sort'):
            validate_settings(settings)
            plan = plan_sort(folder, settings)
            emit('sort_plan', plan)
            if task == 'sort':
                emit('sort_done', execute_plan(folder, plan, log=log, cancel=stopped,
                                               progress=progress, result_callback=result))
        elif task == 'undo_sort':
            emit('undo_done', undo_sort(folder, log=log, cancel=stopped, progress=progress))
        elif task == 'undo_names':
            restored, failed = undo_folder(folder, log=log)
            emit('names_done', (restored, failed))
        else:
            raise ValueError('未知操作')


def serialize_settings(settings):
    return asdict(settings)
