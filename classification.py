"""Previewable, reversible classification of FITS files by filename metrics.

Callers must hold ``fits_quality.directory_lock(folder)`` while planning,
executing or undoing a sort. Nothing recurses through the user's folders.
E and F intentionally use the rounded values displayed in the filename, as
the original BAT scripts did. Temperature comes from ``_26C.fits`` suffixes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_FLOOR
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import uuid

from fits_quality import SUFFIXES, append_event, fingerprint, safe_rename


JOURNAL = '.fits_sort_history.jsonl'
_EXTENSION = r'\.(?:fits|fit|fts)(?:\.(?:gz|fz))?'
_TAG = re.compile(r'^FQ_F(?P<F>\d{3,}\.\d{2})_E(?P<E>[01]\.\d{2})_N(?P<N>\d{4,})__(?=.+)', re.I)
_TEMP = re.compile(r'_(?P<temp>[+-]?\d+(?:\.\d+)?)C' + _EXTENSION + r'\Z', re.I)
_RESERVED = re.compile(r'^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)', re.I)


@dataclass
class Rule:
    metric: str
    lower: float | None = None
    upper: float | None = None
    include_lower: bool = True
    include_upper: bool = True
    folder: str = ''
    auto_folder: bool = False


@dataclass
class SortSettings:
    rules: list[Rule] = field(default_factory=list)
    temperature: bool = False
    temperature_step: float = 0
    mode: str = 'priority'


@dataclass
class PlanItem:
    source: Path
    target: Path | None
    action: str
    reason: str
    metrics: dict[str, float | int] = field(default_factory=dict)
    size: int = 0
    mtime_ns: int = 0
    inode: int = 0
    device: int = 0


def _metric(value):
    if not isinstance(value, str):
        raise ValueError('分类指标必须是 E、N、F 或 temp')
    result = 'temp' if value.lower() in ('temp', 'temperature', '温度') else value.upper()
    if result not in ('E', 'N', 'F', 'temp'):
        raise ValueError('分类指标必须是 E、N、F 或 temp')
    return result


def _safe_component(name):
    return (isinstance(name, str) and name not in ('', '.', '..')
            and not any(ord(ch) < 32 or ch in '<>:"/\\|?*' for ch in name)
            and name[-1] not in ' .'
            and not _RESERVED.match(name)
            and len(name.encode('utf-16-le')) // 2 <= 255)


def _metric_folder_prefix(metric):
    return 'TEMP' if metric == 'temp' else metric


def _boundary_text(value, metric):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('规则边界必须为有限数字')
    text = _number(Decimal(str(value)))
    if metric in ('E', 'F'):
        whole, dot, fractional = text.partition('.')
        text = whole + '.' + fractional.ljust(2, '0')
    return text


def automatic_folder(rule: Rule) -> str:
    """Name the actual interval without rounding away boundary precision."""
    metric = _metric(rule.metric)
    prefix = _metric_folder_prefix(metric)
    lower, upper = rule.lower, rule.upper
    low = _boundary_text(lower, metric) if lower is not None else None
    high = _boundary_text(upper, metric) if upper is not None else None
    if lower is not None and lower == upper and rule.include_lower and rule.include_upper:
        return f'{prefix}_等于{low}'
    # Valid eccentricity can never exceed 1. Keep the common E > 0.8 name short.
    if metric == 'E' and lower is not None and upper == 1 and rule.include_upper:
        upper, high = None, None
    if lower is None and upper is None:
        return f'{prefix}_全部'
    if lower is not None and upper is not None and rule.include_lower and rule.include_upper:
        return f'{prefix}_{low}至{high}'
    components = []
    if lower is not None:
        components.append(('大于等于' if rule.include_lower else '大于') + low)
    if upper is not None:
        components.append(('小于等于' if rule.include_upper else '小于') + high)
    return prefix + '_' + '_'.join(components)


def rule_folder(rule: Rule) -> str:
    return automatic_folder(rule) if rule.auto_folder else rule.folder


def validate_settings(settings: SortSettings):
    """Raise ValueError for invalid rules, before any directory is changed.

    Overlapping rules are intentional: priority mode uses the first match;
    nested mode uses the first match per metric. Empty rules are valid for
    temperature-only sorting or a no-op preview.
    """
    if not isinstance(settings, SortSettings):
        raise ValueError('分类设置无效')
    if settings.mode not in ('priority', 'nested'):
        raise ValueError('分类模式必须为优先级分类或多指标组合分类')
    try:
        step = float(settings.temperature_step)
    except (TypeError, ValueError, OverflowError):
        raise ValueError('温度间隔必须为 0（逐温度分类）或正数') from None
    if not math.isfinite(step) or step < 0:
        raise ValueError('温度间隔必须为 0（逐温度分类）或正数')
    for index, rule in enumerate(settings.rules, 1):
        if not isinstance(rule, Rule):
            raise ValueError(f'第 {index} 条规则无效')
        metric = _metric(rule.metric)
        if not isinstance(rule.auto_folder, bool):
            raise ValueError('自动命名选项必须为开启或关闭')
        for value in (rule.lower, rule.upper):
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f'第 {index} 条规则的边界必须为有限数字')
            if metric == 'E' and not 0 <= value <= 1:
                raise ValueError('离心率 E 的边界应在 0 至 1 之间')
            if metric == 'N' and (value < 0 or value != int(value)):
                raise ValueError('星数 N 的边界必须为非负整数')
            if metric == 'F' and value < 0:
                raise ValueError('星点大小 F 的边界必须为非负数')
        if rule.lower is not None and rule.upper is not None:
            if rule.lower > rule.upper or (rule.lower == rule.upper and not (rule.include_lower and rule.include_upper)):
                raise ValueError(f'第 {index} 条规则的范围为空或上下限倒置')
        if not _safe_component(rule_folder(rule)):
            raise ValueError(f'第 {index} 条规则的文件夹名称无效；请填写单个子文件夹名称')


def filename_metrics(name: str):
    """Return only valid displayed metrics; REVIEW/ERROR do not supply N."""
    values = {}
    if not name.lower().endswith(SUFFIXES):
        return values
    match = _TAG.match(name)
    if match:
        f, e = float(match['F']), float(match['E'])
        if math.isfinite(f) and 0 <= e <= 1:
            values.update(F=f, E=e, N=int(match['N']))
    match = _TEMP.search(name)
    if match:
        temp = float(match['temp'])
        if math.isfinite(temp):
            values['temp'] = temp
    return values


def _is_link(path: Path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def _root(folder):
    root = Path(folder).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('请选择照片文件夹')
    return root


def _checked_path(root: Path, path: Path, *, create=False, top_file=False):
    """Validate lexical containment and every existing component for links."""
    path = Path(os.path.abspath(path))
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        raise ValueError('文件路径超出所选照片文件夹') from None
    if not parts or not all(_safe_component(part) for part in parts):
        raise ValueError('文件路径无效')
    if top_file and len(parts) != 1:
        raise ValueError('只允许处理所选照片文件夹的本层文件')
    current = root
    for part in parts[:-1]:
        current /= part
        if _is_link(current):
            raise ValueError(f'子文件夹是链接或联接点：{current.name}')
        if current.exists():
            if not current.is_dir():
                raise FileExistsError(f'子文件夹名称被文件占用：{current.name}')
        elif create:
            current.mkdir()
            if _is_link(current) or not current.is_dir():
                raise ValueError(f'子文件夹状态异常：{current.name}')
    if _is_link(path):
        raise ValueError(f'文件是链接或重解析点：{path.name}')
    return path


def _number(value):
    # Decimal keeps user-specified boundaries stable, including negative bins.
    result = format(value, 'f').rstrip('0').rstrip('.') if '.' in format(value, 'f') else format(value, 'f')
    return '0' if result in ('-0', '+0', '') else result


def temperature_folder(value, step=0):
    value, step = Decimal(str(value)), Decimal(str(step))
    if not step:
        return 'TEMP_' + _number(value)
    low = (value / step).to_integral_value(rounding=ROUND_FLOOR) * step
    return f'TEMP_{_number(low)}至{_number(low + step)}'


def _matches(rule, values):
    value = values.get(_metric(rule.metric))
    if value is None:
        return False
    if rule.lower is not None and (value < rule.lower or (value == rule.lower and not rule.include_lower)):
        return False
    if rule.upper is not None and (value > rule.upper or (value == rule.upper and not rule.include_upper)):
        return False
    return True


def plan_sort(folder: Path, settings: SortSettings) -> list[PlanItem]:
    """Read-only plan for top-level FITS; no directory or journal is created.

    Nested mode records one directory per configured metric. At least one
    numeric rule must match before unmatched/missing metric buckets are used;
    otherwise the original keep-in-place behavior remains in effect.
    """
    validate_settings(settings)
    root = _root(folder)
    result = []
    groups = {}
    for index, rule in enumerate(settings.rules, 1):
        groups.setdefault(_metric(rule.metric), []).append((index, rule))
    for path in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        if not path.name.lower().endswith(SUFFIXES):
            continue
        values = filename_metrics(path.name)
        item = PlanItem(path, None, 'skip', '', values)
        try:
            _checked_path(root, path, top_file=True)
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                continue
            item.size, item.mtime_ns = info.st_size, info.st_mtime_ns
            item.inode, item.device = info.st_ino, info.st_dev
            destination, reasons = root, []
            if settings.mode == 'priority':
                for index, rule in enumerate(settings.rules, 1):
                    if _matches(rule, values):
                        destination /= rule_folder(rule)
                        reasons.append(f'匹配第 {index} 条 {_metric(rule.metric)} 规则')
                        break
            else:
                # Group order follows each metric's FIRST appearance, while
                # overlapping ranges within a metric use its first match.
                hits = [(metric, next(((index, rule) for index, rule in rules
                                      if _matches(rule, values)), None))
                        for metric, rules in groups.items()]
                if any(hit is not None for metric, hit in hits):
                    for metric, hit in hits:
                        if hit is not None:
                            index, rule = hit
                            destination /= rule_folder(rule)
                            reasons.append(f'{metric} 匹配第 {index} 条规则')
                        else:
                            reason = '无指标' if metric not in values else '未命中'
                            destination /= f'{_metric_folder_prefix(metric)}_{reason}'
                            reasons.append(f'{metric} {reason}，单独分组')
            if settings.temperature and 'temp' in values:
                destination /= temperature_folder(values['temp'], settings.temperature_step)
                reasons.append('按文件名温度分类')
            if destination == root:
                item.action = 'keep'
                item.reason = ('REVIEW / ERROR 无可靠 F、E、N，保留原处' if path.name.upper().startswith(('FQ_REVIEW_', 'FQ_ERROR__'))
                               else '未匹配分类规则，保留原处')
            else:
                item.target = _checked_path(root, destination / path.name)
                if item.target.exists():
                    item.action, item.reason = 'conflict', '目标已有同名文件或文件夹，保留原处'
                else:
                    item.action, item.reason = 'move', '；'.join(reasons)
        except (OSError, ValueError) as exc:
            item.action, item.reason = 'skip', str(exc)
        result.append(item)
    return result


def _cancelled(cancel):
    return bool(cancel and (cancel() if callable(cancel) else cancel.is_set()))


def _summary():
    return dict(moved=0, kept=0, skipped=0, conflicts=0, errors=0, cancelled=False)


def _same_snapshot(info, item):
    return (info.st_size, info.st_mtime_ns, info.st_ino, info.st_dev) == (item.size, item.mtime_ns, item.inode, item.device)


def execute_plan(folder: Path, plan: list[PlanItem], log=print, cancel=None, progress=None,
                 result_callback=None):
    """Execute a plan under the caller's directory lock; never overwrite.

    Each move has an fsynced write-ahead hash record. Cancellation stops before
    the next move; files already moved can be returned by ``undo_sort``.
    ``result_callback(item, action, reason)`` receives actual outcomes, including
    cancelled entries. UI callback failures cannot change a successful move.
    """
    root, summary = _root(folder), _summary()
    journal = root / JOURNAL
    _checked_path(root, journal, top_file=True)
    run = uuid.uuid4().hex
    seen = set()

    def notify(item, action, reason):
        if result_callback is not None:
            try:
                result_callback(item, action, reason)
            except Exception as exc:
                try:
                    log(f'界面结果更新失败，文件操作结果不受影响：{exc}')
                except Exception:
                    pass

    def cancelled_from(index):
        summary['cancelled'] = True
        for remaining in plan[index:]:
            notify(remaining, 'cancelled', '任务已停止，此项未执行')

    for index, item in enumerate(plan, 1):
        if _cancelled(cancel):
            cancelled_from(index - 1)
            break
        if item.action != 'move':
            summary[{'keep': 'kept', 'conflict': 'conflicts'}.get(item.action, 'skipped')] += 1
            if item.action in ('conflict', 'skip'):
                log(f'{item.reason}：{item.source.name}')
            notify(item, item.action if item.action in ('keep', 'conflict') else 'skip', item.reason)
            if progress:
                progress(index, len(plan))
            continue
        event = None
        moved = False
        outcome, reason = 'error', ''
        try:
            source = _checked_path(root, item.source, top_file=True)
            if source in seen:
                raise ValueError('分类计划包含重复文件')
            seen.add(source)
            if not source.name.lower().endswith(SUFFIXES):
                raise ValueError('只允许分类 FITS 文件')
            if item.target is None:
                raise ValueError('分类计划缺少目标路径')
            target = _checked_path(root, item.target)
            if target.parent == root or target.name != source.name:
                raise ValueError('分类只能保持文件名移动到子文件夹')
            if target.exists():
                raise FileExistsError(f'目标已有同名文件：{target.name}')
            info = source.stat()
            if not stat.S_ISREG(info.st_mode) or not _same_snapshot(info, item):
                raise ValueError('文件在预览后发生变化，请重新预览')
            digest = fingerprint(source)
            if not _same_snapshot(source.stat(), item):
                raise ValueError('文件在校验期间发生变化，保留原处')
            if _cancelled(cancel):
                cancelled_from(index - 1)
                break
            _checked_path(root, target, create=True)
            _checked_path(root, journal, top_file=True)
            event = dict(event='sort_move', run=run, op=uuid.uuid4().hex,
                         source=source.name, target=target.relative_to(root).as_posix(),
                         size=item.size, sha256=digest)
            append_event(journal, event)
            # Recheck after the durable journal write, before the atomic rename.
            _checked_path(root, source, top_file=True)
            _checked_path(root, target)
            if not _same_snapshot(source.stat(), item):
                raise ValueError('文件在移动前发生变化，保留原处')
            safe_rename(source, target)
            moved = True
            summary['moved'] += 1
            outcome, reason = 'moved', f'已移到 {target.parent.relative_to(root)}'
        except Exception as exc:
            if isinstance(exc, FileExistsError):
                summary['conflicts'] += 1
                outcome = 'conflict'
            else:
                summary['errors'] += 1
                outcome = 'error'
            reason = str(exc)
            if event is not None and not moved:
                try:
                    append_event(journal, dict(event='sort_failed', run=run, op=event['op']))
                except OSError:
                    pass  # The write-ahead record can still be reconciled at undo.
        # Notify only after the file operation result is fixed. A UI/logging
        # failure must never turn an already completed move into a fake error.
        notify(item, outcome, reason)
        if moved:
            log(f'{reason}：{item.source.name}')
        else:
            log(f'分类未完成，未覆盖目标：{item.source.name}；{reason}')
        if progress:
            progress(index, len(plan))
    log(f"分类结束：移动 {summary['moved']}，保留 {summary['kept']}，跳过 {summary['skipped']}，重名 {summary['conflicts']}，失败 {summary['errors']}。")
    return summary


def _journal_path(root, value, *, top=False):
    if not isinstance(value, str) or '\\' in value or PureWindowsPath(value).is_absolute():
        raise ValueError('分类记录含有不安全路径')
    parts = PurePosixPath(value).parts
    if not parts or any(not _safe_component(p) for p in parts):
        raise ValueError('分类记录含有不安全路径')
    return _checked_path(root, root.joinpath(*parts), top_file=top)


def undo_sort(folder: Path, log=print, cancel=None, progress=None):
    """Return the latest outstanding sort batch to the selected root folder.

    Retries reconcile interrupted moves and restores using the recorded hash.
    Changed files, occupied destinations and untrusted paths are left alone.
    """
    root, summary = _root(folder), _summary()
    summary['restored'] = 0
    journal = _checked_path(root, root / JOURNAL, top_file=True)
    if not journal.exists():
        log('未找到分类记录，没有移动文件。')
        return summary
    moves, resolved, order = {}, set(), []
    for line in journal.read_text(encoding='utf-8').splitlines():
        try:
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError()
            op = event.get('op')
            if not isinstance(op, str):
                continue
            if event.get('event') == 'sort_move':
                run = event.get('run')
                if not isinstance(run, str):
                    continue
                moves[op] = event
                if run not in order:
                    order.append(run)
            elif event.get('event') in ('sort_restored', 'sort_failed'):
                resolved.add(op)
        except (ValueError, TypeError):
            log('已忽略一行不完整的分类记录。')
    run = next((r for r in reversed(order) if any(e['run'] == r and op not in resolved for op, e in moves.items())), None)
    if run is None:
        log('没有需要撤销的分类批次。')
        return summary
    pending = [e for op, e in moves.items() if op not in resolved and e['run'] == run]
    for index, event in enumerate(reversed(pending), 1):
        if _cancelled(cancel):
            summary['cancelled'] = True
            break
        try:
            source = _journal_path(root, event.get('target'))
            target = _journal_path(root, event.get('source'), top=True)
            if source.parent == root or source.name != target.name or not target.name.lower().endswith(SUFFIXES):
                raise ValueError('分类记录路径格式不正确')
            digest, size = event.get('sha256'), event.get('size')
            if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest) or not isinstance(size, int) or size < 0:
                raise ValueError('分类记录缺少有效校验信息')
            if not source.exists():
                if target.is_file() and target.stat().st_size == size and fingerprint(target) == digest:
                    # Either the planned move never happened, or restore finished
                    # before a crash interrupted its completion journal entry.
                    append_event(journal, dict(event='sort_restored', run=run, op=event['op']))
                    summary['skipped'] += 1
                else:
                    raise ValueError('分类文件已不在记录位置，无法自动恢复')
            else:
                if target.exists():
                    raise FileExistsError('根目录已有同名文件，保留双方文件')
                before = source.stat()
                if not stat.S_ISREG(before.st_mode) or before.st_size != size or fingerprint(source) != digest:
                    raise ValueError('文件内容与分类记录不符，保留原处')
                after = source.stat()
                if (before.st_size, before.st_mtime_ns, before.st_ino, before.st_dev) != (after.st_size, after.st_mtime_ns, after.st_ino, after.st_dev):
                    raise ValueError('文件在恢复校验期间发生变化')
                if _cancelled(cancel):
                    summary['cancelled'] = True
                    break
                _checked_path(root, source)
                _checked_path(root, target, top_file=True)
                safe_rename(source, target)
                summary['restored'] += 1
                append_event(journal, dict(event='sort_restored', run=run, op=event['op']))
                log(f'已移回照片文件夹：{target.name}')
        except Exception as exc:
            summary['conflicts' if isinstance(exc, FileExistsError) else 'errors'] += 1
            log(f"未撤销分类 {event.get('source', '')}：{exc}")
        if progress:
            progress(index, len(pending))
    log(f"撤销分类结束：恢复 {summary['restored']}，重名 {summary['conflicts']}，失败 {summary['errors']}。")
    return summary
