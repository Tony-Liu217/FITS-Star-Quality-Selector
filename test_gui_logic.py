"""Workflow regressions without driving a live Tk window or user photographs."""
from dataclasses import asdict
from concurrent.futures import Future
from pathlib import Path
import threading

import pytest

import cpu_parallel as cpu
import fits_quality as fq
import gui_logic as gl
from classification import Rule, SortSettings, JOURNAL, rule_folder
from test_fits_quality import save, star_field


def settings_n():
    return SortSettings([Rule('N', 10, None, True, True, '已选星数')])


@pytest.mark.parametrize('task', ['undo_sort', 'undo_names', 'sort', 'sort_preview'])
def test_gui_classify_and_undo_do_not_depend_on_analysis_inputs(tmp_path, task):
    from types import SimpleNamespace
    from gui import FitsApp
    def field(value):
        return SimpleNamespace(get=lambda: value)
    app = SimpleNamespace(folder=field(str(tmp_path)), max_stars=field('bad'),
                          threshold=field('bad'), workers=field('bad'), memory=field('bad'),
                          temp_step=field('bad'), temperature=field(False),
                          sort_mode=field('优先级分类（首条命中）'),
                          auto_sort=field(False), rules=gl.default_rules())
    folder, config, performance, settings = FitsApp.collect(app, task)
    assert folder == tmp_path and performance == {}
    if task.startswith('sort'):
        assert settings.rules == gl.default_rules()


def test_default_rules_are_independent_and_round_trip():
    original = gl.default_rules()
    settings = SortSettings(original, temperature=True, temperature_step=5)
    assert gl.restore_sort_settings(gl.serialize_settings(settings)) == settings
    original[0].lower = .9
    assert gl.default_rules()[0].lower == .8
    # The original E BAT included both 0.6 and 0.8 in the middle category.
    assert gl.default_rules()[1] == Rule('E', .6, .8, True, True, '离心率_0.60至0.80', auto_folder=True)
    assert gl.default_rules()[2].upper == 100 and not gl.default_rules()[2].include_upper
    assert all(rule.auto_folder for rule in gl.default_rules())


def test_old_default_name_migrates_using_changed_thresholds_without_changing_routing():
    old = {'rules': [{'metric': 'N', 'lower': 1000, 'upper': None,
                     'folder': 'N_100至190'},
                    {'metric': 'E', 'lower': .7, 'upper': .9,
                     'folder': '离心率_0.60至0.80'}]}
    restored = gl.restore_sort_settings(old)
    assert restored.mode == 'priority'
    assert all(rule.auto_folder for rule in restored.rules)
    assert rule_folder(restored.rules[0]) == 'N_大于等于1000'
    assert '0.70' in rule_folder(restored.rules[1]) and '0.90' in rule_folder(restored.rules[1])
    restored.rules[0].lower = 1500
    assert rule_folder(restored.rules[0]) == 'N_大于等于1500'
    assert 'auto_folder' not in old['rules'][0]  # Loading must not mutate stored input.


def test_settings_migration_preserves_custom_names_and_explicit_naming_choice():
    old = {'rules': [{'metric': 'N', 'lower': 1000, 'folder': '我选的高星数'},
                    {'metric': 'N', 'upper': 500, 'folder': 'N_100至190', 'auto_folder': False},
                    {'metric': 'N', 'upper': 1000, 'folder': ''},
                    {'metric': 'F', 'upper': 3.0, 'folder': 'N_100至190'}]}
    restored = gl.restore_sort_settings(old)
    assert [r.auto_folder for r in restored.rules] == [False, False, True, False]
    assert rule_folder(restored.rules[0]) == '我选的高星数'
    assert rule_folder(restored.rules[1]) == 'N_100至190'
    # A familiar name attached to another metric is still a user custom name.
    assert rule_folder(restored.rules[3]) == 'N_100至190'


def test_nested_mode_and_automatic_names_survive_preference_round_trip():
    settings = SortSettings([Rule('N', 1000, None, folder='旧标签', auto_folder=True),
                             Rule('E', .6, .8, folder='自定义椭圆组')],
                            temperature=True, temperature_step=5, mode='nested')
    assert gl.restore_sort_settings(gl.serialize_settings(settings)) == settings


@pytest.mark.parametrize('value', [
    {'rules': None},
    {'rules': [{'metric': 'N', 'folder': '../outside'}]},
    {'rules': [{'metric': 'E', 'lower': float('nan'), 'folder': 'bad'}]},
    {'rules': [{'metric': 'N', 'lower': -1, 'folder': 'bad'}]},
    {'rules': [{'unexpected': True}]},
    {'temperature_step': -1},
    {'temperature_step': 'broken'},
    {'mode': 'unknown'},
])
def test_broken_sort_settings_restore_defaults(value):
    assert gl.restore_sort_settings(value) == SortSettings(gl.default_rules())


def test_preferences_missing_corrupt_and_atomic_round_trip(tmp_path):
    path = tmp_path/'profile'/'settings.json'
    assert gl.load_preferences(path) == {}
    value = {'max_stars': '2000', 'sort': asdict(settings_n())}
    gl.save_preferences(value, path)
    assert gl.load_preferences(path) == value
    assert list(path.parent.glob('*.tmp')) == []
    path.write_bytes(b'\xff\xfe broken')
    assert gl.load_preferences(path) == {}
    path.write_text('[]', encoding='utf-8')
    assert gl.load_preferences(path) == {}


def test_preview_does_not_rename_or_sort_even_when_auto_sort_checked(tmp_path, monkeypatch):
    path = save(tmp_path/'只统计_25C.fits', star_field())
    digest = fq.fingerprint(path)
    events = []
    monkeypatch.setattr(gl, 'plan_sort', lambda *a: pytest.fail('preview must not classify'))
    # Classification settings do not affect a read-only measurement run.
    invalid = SortSettings([Rule('N', 0, None, folder='../bad')])
    gl.run_workflow('preview', tmp_path, fq.Config(max_stars=10), {'workers': 1}, invalid,
                    auto_sort=True, emit=lambda k, v: events.append((k, v)))
    assert path.exists() and fq.fingerprint(path) == digest
    assert not (tmp_path/JOURNAL).exists()
    assert not (tmp_path/'.fits_quality_history.jsonl').exists()
    assert [v['action'] for k, v in events if k == 'row'] == ['preview']
    assert any(k == 'report' and Path(v).is_file() for k, v in events)


def test_auto_sort_uses_only_this_runs_successful_current_names(tmp_path, monkeypatch):
    rows = []
    cases = [('fresh', 'OK', 'renamed'), ('unchanged', 'OK', 'unchanged'),
             ('failed', 'OK', 'rename_failed'), ('deferred', 'DEFERRED', 'deferred'),
             ('review', 'REVIEW', 'renamed'), ('skipped', 'SKIP', 'skip')]
    for label, status, action in cases:
        name = f'FQ_F003.00_E0.20_N0200__{label}_25C.fits'
        (tmp_path/name).write_bytes(label.encode())
        rows.append(dict(current_name=name, status=status, action=action))
    stale = tmp_path/'FQ_F003.00_E0.20_N0200__not_in_this_run_25C.fits'
    stale.write_bytes(b'previous run')
    monkeypatch.setattr(gl, 'analyze_folder', lambda *a, **kw: (None, rows))
    events = []
    gl.run_workflow('analyze', tmp_path, fq.Config(), {'workers': 1}, settings_n(),
                    auto_sort=True, emit=lambda k, v: events.append((k, v)))
    moved = {p.name for p in (tmp_path/'已选星数').iterdir()}
    assert moved == {r['current_name'] for r in rows[:2]}
    assert all((tmp_path/r['current_name']).exists() for r in rows[2:])
    assert stale.exists()
    assert next(v for k, v in events if k == 'sort_done')['moved'] == 2


def test_full_synthetic_workflow_analysis_sort_and_both_undos(tmp_path):
    originals = {}
    for i in range(3):
        path = save(tmp_path/f'流程测试 {i}_25C.fits', star_field(sx=1.5+i*.2))
        originals[path.name] = fq.fingerprint(path)
    events = []
    emit = lambda k, v: events.append((k, v))
    gl.run_workflow('analyze', tmp_path, fq.Config(max_stars=20), {'workers': 2},
                    settings_n(), auto_sort=True, emit=emit)
    assert not list(tmp_path.glob('*.fits'))
    classified = list((tmp_path/'已选星数').glob('*.fits'))
    assert len(classified) == 3
    assert {fq.original_name(p.name): fq.fingerprint(p) for p in classified} == originals
    assert next(v for k, v in events if k == 'analysis_done')['ok'] == 3
    assert next(v for k, v in events if k == 'sort_done')['moved'] == 3
    assert any(k == 'resources' and v['workers'] >= 1 for k, v in events)
    assert [v for k, v in events if k == 'progress'][:3] == [(1, 3), (2, 3), (3, 3)]
    gl.run_workflow('undo_sort', tmp_path, None, None, None, emit=emit)
    assert next(v for k, v in events if k == 'undo_done')['restored'] == 3
    assert len(list(tmp_path.glob('FQ_*.fits'))) == 3
    gl.run_workflow('undo_names', tmp_path, None, None, None, emit=emit)
    assert next(v for k, v in events if k == 'names_done') == (3, 0)
    assert {p.name: fq.fingerprint(p) for p in tmp_path.glob('*.fits')} == originals


def test_cancel_after_analysis_does_not_start_auto_sort(tmp_path, monkeypatch):
    cancel = threading.Event()
    rows = [dict(current_name='unused.fits', status='OK', action='renamed')]
    monkeypatch.setattr(gl, 'analyze_folder', lambda *a, **kw: (None, rows))
    monkeypatch.setattr(gl, 'plan_sort', lambda *a: pytest.fail('cancel must stop classification'))
    def emit(kind, value):
        if kind == 'analysis_done':
            cancel.set()
    with pytest.raises(cpu.ProcessingCancelled):
        gl.run_workflow('analyze', tmp_path, fq.Config(), {'workers': 1}, settings_n(),
                        auto_sort=True, emit=emit, cancel=cancel)


def test_cancelled_before_start_does_not_call_analysis(tmp_path, monkeypatch):
    cancel = threading.Event()
    cancel.set()
    monkeypatch.setattr(gl, 'analyze_folder', lambda *a, **kw: pytest.fail('cancelled'))
    with pytest.raises(cpu.ProcessingCancelled):
        gl.run_workflow('analyze', tmp_path, fq.Config(), {'workers': 1}, settings_n(), cancel=cancel)
    # The task's lock was released even when it was cancelled before work.
    with fq.directory_lock(tmp_path):
        pass


def test_sort_preview_is_read_only_and_cancelled_sort_is_recoverable(tmp_path):
    names = [f'FQ_F003.00_E0.20_N1000__batch{i}.fits' for i in range(3)]
    for name in names:
        (tmp_path/name).write_bytes(name.encode())
    events = []
    gl.run_workflow('sort_preview', tmp_path, None, None, settings_n(),
                    emit=lambda k, v: events.append((k, v)))
    assert all((tmp_path/name).is_file() for name in names)
    assert not (tmp_path/JOURNAL).exists()
    assert len(next(v for k, v in events if k == 'sort_plan')) == 3
    cancel = threading.Event()
    def emit(kind, value):
        events.append((kind, value))
        if kind == 'progress' and value[0] == 1:
            cancel.set()
    gl.run_workflow('sort', tmp_path, None, None, settings_n(), emit=emit, cancel=cancel)
    done = next(v for k, v in events if k == 'sort_done')
    assert done['moved'] == 1 and done['cancelled']
    assert len(list(tmp_path.glob('*.fits'))) == 2
    gl.run_workflow('undo_sort', tmp_path, None, None, None)
    assert all((tmp_path/name).is_file() for name in names)


def test_conflict_is_reported_and_both_files_are_preserved(tmp_path):
    name = 'FQ_F003.00_E0.20_N1000__conflict.fits'
    source = tmp_path/name
    source.write_bytes(b'original')
    dest = tmp_path/'已选星数'
    dest.mkdir()
    (dest/name).write_bytes(b'different destination')
    events = []
    gl.run_workflow('sort', tmp_path, None, None, settings_n(), emit=lambda k, v: events.append((k, v)))
    summary = next(v for k, v in events if k == 'sort_done')
    assert summary['conflicts'] == 1 and summary['moved'] == 0
    assert source.read_bytes() == b'original'
    assert (dest/name).read_bytes() == b'different destination'
    outcomes = [value for kind, value in events if kind == 'sort_item']
    assert len(outcomes) == 1 and outcomes[0][:2] == (str(source), 'conflict')


def test_nested_classification_workflow_reports_actual_results_and_undoes(tmp_path):
    rules = [Rule('N', 1000, None, folder='N_100至190', auto_folder=True),
             Rule('E', .6, .8, folder='离心率_0.60至0.80', auto_folder=True)]
    settings = SortSettings(rules, mode='nested')
    names = ['FQ_F003.00_E0.65_N2000__cross_25C.fits',
             'FQ_F003.00_E0.20_N2000__single_25C.fits',
             'FQ_F003.00_E0.20_N0999__neither_25C.fits']
    hashes = {}
    for name in names:
        source = tmp_path/name
        source.write_bytes(name.encode('utf-8'))
        hashes[name] = fq.fingerprint(source)
    events = []
    emit = lambda kind, value: events.append((kind, value))
    gl.run_workflow('sort_preview', tmp_path, None, None, settings, emit=emit)
    assert all((tmp_path/name).is_file() for name in names)
    assert not any(kind == 'sort_item' for kind, value in events)
    preview = {item.source.name: (item.action, item.target)
               for item in next(value for kind, value in events if kind == 'sort_plan')}
    assert preview[names[0]][1] == tmp_path/rule_folder(rules[0])/rule_folder(rules[1])/names[0]
    assert preview[names[1]][1] == tmp_path/rule_folder(rules[0])/'E_未命中'/names[1]
    assert preview[names[2]][0] == 'keep'
    events.clear()
    gl.run_workflow('sort', tmp_path, None, None, settings, emit=emit)
    outcomes = {Path(value[0]).name: value[1] for kind, value in events if kind == 'sort_item'}
    assert outcomes == {names[0]: 'moved', names[1]: 'moved', names[2]: 'keep'}
    assert next(value for kind, value in events if kind == 'sort_done')['moved'] == 2
    # Queued plan rows stay plans; outcomes are separate immutable snapshots.
    plan = next(value for kind, value in events if kind == 'sort_plan')
    assert {item.action for item in plan} == {'move', 'keep'}
    for name in names[:2]:
        assert fq.fingerprint(preview[name][1]) == hashes[name]
    gl.run_workflow('undo_sort', tmp_path, None, None, None)
    assert {name: fq.fingerprint(tmp_path/name) for name in names} == hashes


def test_late_pool_failure_preserves_finished_falsy_results(monkeypatch):
    """Force completed result 0 to precede a later failure in the ready batch."""
    class FakePool:
        def __init__(self, **kwargs):
            pass
        def submit(self, job, *args):
            future = Future()
            if job is cpu._ready:
                future.set_result(True)
            elif args[0] == 1:
                future.set_exception(RuntimeError('late task failed'))
            else:
                future.set_result(args[0])
            return future
        def shutdown(self, **kwargs):
            pass
    monkeypatch.setattr(cpu, 'ProcessPoolExecutor', FakePool)
    results = list(cpu.ordered_jobs([0, 1, 2], None, 3, lambda value, config: value,
                                   lambda reason: ('deferred', reason), log=lambda s: None))
    assert [i for i, value in results] == [0, 1, 2]
    assert results[0] == (0, 0) and results[2] == (2, 2)
    assert results[1][1][0] == 'deferred'
