"""Classification boundaries, actual moves/undo, and containment safety."""
from dataclasses import replace
import json
import threading

import pytest

import classification as c
from fits_quality import append_event, fingerprint


def photo(root, *, e='.80', n=200, f='002.37', temp='26', label='image', ext='.fits'):
    name = f'FQ_F{f}_E0{e}_N{n:04d}__{label}'
    if temp is not None:
        name += f'_{temp}C'
    path = root / (name + ext)
    path.write_bytes(('payload:' + name).encode('utf-8'))
    return path


def e_rules():
    return c.SortSettings([
        c.Rule('E', .8, None, False, True, '离心率_大于0.80'),
        c.Rule('E', .6, .8, True, True, '离心率_0.60至0.80'),
    ])


def quiet(*args):
    pass


def test_e_boundaries_preview_no_writes_and_undo(tmp_path):
    original = {}
    for e in ('.59', '.60', '.79', '.80', '.81'):
        p = photo(tmp_path, e=e, label=e)
        original[p.name] = p.read_bytes()
    before = sorted(p.name for p in tmp_path.iterdir())
    plan = c.plan_sort(tmp_path, e_rules())
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    actual = {p.metrics['E']: p for p in plan}
    assert actual[.59].action == 'keep'
    for e in (.6, .79, .8):
        assert actual[e].target.parent.name == '离心率_0.60至0.80'
    assert actual[.81].target.parent.name == '离心率_大于0.80'
    result = c.execute_plan(tmp_path, plan, quiet)
    assert result == dict(moved=4, kept=1, skipped=0, conflicts=0, errors=0, cancelled=False)
    assert c.undo_sort(tmp_path, quiet)['restored'] == 4
    assert {p.name: p.read_bytes() for p in tmp_path.glob('*.fits')} == original
    assert c.undo_sort(tmp_path, quiet)['restored'] == 0


def test_n_2000_and_rule_order(tmp_path):
    for n in (999, 1000, 1001, 2000):
        photo(tmp_path, n=n, label=str(n))
    settings = c.SortSettings([
        c.Rule('N', None, 1000, True, False, 'N_不足1000'),
        c.Rule('N', 1000, None, True, True, 'N_至少1000'),
        c.Rule('E', 0, 1, True, True, '第三条不会覆盖前两条'),
    ])
    plan = c.plan_sort(tmp_path, settings)
    assert {p.metrics['N']: p.target.parent.name for p in plan} == {
        999: 'N_不足1000', 1000: 'N_至少1000', 1001: 'N_至少1000', 2000: 'N_至少1000'}


@pytest.mark.parametrize('name', ['FQ_REVIEW_N0002__x.fits', 'FQ_ERROR__x.fits', 'raw.fits', 'FQ_F002.37_E1.20_N0200__x.fits'])
def test_invalid_quality_not_classified_by_n(tmp_path, name):
    (tmp_path / name).write_bytes(b'image')
    plan = c.plan_sort(tmp_path, c.SortSettings([c.Rule('N', upper=1000, folder='low')]))
    assert len(plan) == 1 and plan[0].action == 'keep'
    assert 'N' not in plan[0].metrics


@pytest.mark.parametrize('ext', ['.fit', '.fts', '.fits', '.FIT', '.fits.gz', '.fits.fz', '.fit.GZ', '.FTS.FZ'])
def test_extensions_special_names_and_nonrecursive(tmp_path, ext):
    p = photo(tmp_path, e='.90', ext=ext, label='中文 [] & ! %PATH% ^')
    (tmp_path / 'nested').mkdir()
    photo(tmp_path / 'nested', e='.90')
    (tmp_path / 'unrelated.txt').write_bytes(b'untouched')
    plan = c.plan_sort(tmp_path, e_rules())
    assert len(plan) == 1 and plan[0].source == p
    assert c.execute_plan(tmp_path, plan, quiet)['moved'] == 1
    assert c.undo_sort(tmp_path, quiet)['restored'] == 1
    assert (tmp_path / 'unrelated.txt').read_bytes() == b'untouched'
    assert len(list((tmp_path / 'nested').iterdir())) == 1


@pytest.mark.parametrize('value,step,expected', [
    ('26', 0, 'TEMP_26'), ('-10.5', 0, 'TEMP_-10.5'), ('+2.50', 0, 'TEMP_2.5'),
    ('-0.0', 0, 'TEMP_0'), ('26', 5, 'TEMP_25至30'), ('30', 5, 'TEMP_30至35'),
    ('-0.1', .1, 'TEMP_-0.1至0'), ('-1', 5, 'TEMP_-5至0'), ('0.3', .1, 'TEMP_0.3至0.4'),
])
def test_temperature_groups(tmp_path, value, step, expected):
    photo(tmp_path, temp=value)
    plan = c.plan_sort(tmp_path, c.SortSettings(temperature=True, temperature_step=step))
    assert plan[0].target.parent.name == expected


def test_temperature_nests_after_rule_or_root_and_handles_untagged(tmp_path):
    photo(tmp_path, e='.90', label='bad')
    photo(tmp_path, e='.20', label='good', temp='-10')
    (tmp_path / 'dark_-10C.fits').write_bytes(b'dark')
    photo(tmp_path, e='.90', label='no_temp', temp=None)
    settings = e_rules()
    settings.temperature = True
    plan = c.plan_sort(tmp_path, settings)
    targets = {p.source.name: p.target.relative_to(tmp_path).parts[:-1] for p in plan}
    assert targets['dark_-10C.fits'] == ('TEMP_-10',)
    assert next(v for k, v in targets.items() if 'bad_' in k) == ('离心率_大于0.80', 'TEMP_26')
    assert next(v for k, v in targets.items() if 'good_' in k) == ('TEMP_-10',)
    assert next(v for k, v in targets.items() if 'no_temp.' in k) == ('离心率_大于0.80',)
    assert c.execute_plan(tmp_path, plan, quiet)['moved'] == 4
    assert c.undo_sort(tmp_path, quiet)['restored'] == 4


@pytest.mark.parametrize('folder', ['../outside', '..', '.', 'x/y', 'x\\y', 'C:\\tmp', 'CON', 'con.txt', 'LPT1', 'a:', 'trailing.', 'trailing ', '', 'a\x00b'])
def test_reject_unsafe_folder_before_change(tmp_path, folder):
    with pytest.raises(ValueError):
        c.plan_sort(tmp_path, c.SortSettings([c.Rule('N', folder=folder)]))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('rule', [
    c.Rule('?', folder='x'), c.Rule('E', lower=-.1, folder='x'),
    c.Rule('E', upper=1.1, folder='x'), c.Rule('F', lower=float('nan'), folder='x'),
    c.Rule('N', upper=1000.5, folder='x'), c.Rule('N', lower=1000, upper=100, folder='x'),
    c.Rule('F', lower=1, upper=1, include_lower=False, folder='x'),
])
def test_invalid_numeric_rules(rule):
    with pytest.raises(ValueError):
        c.validate_settings(c.SortSettings([rule]))


def test_conflicts_before_and_after_preview_never_overwrite(tmp_path):
    p = photo(tmp_path, e='.90')
    plan = c.plan_sort(tmp_path, e_rules())
    target = plan[0].target
    target.parent.mkdir()
    target.write_bytes(b'previous photo')
    assert c.execute_plan(tmp_path, plan, quiet)['conflicts'] == 1
    assert p.exists() and target.read_bytes() == b'previous photo'
    assert c.plan_sort(tmp_path, e_rules())[0].action == 'conflict'
    assert not (tmp_path / c.JOURNAL).exists()


def test_file_changed_after_preview_kept(tmp_path):
    p = photo(tmp_path, e='.90')
    plan = c.plan_sort(tmp_path, e_rules())
    p.write_bytes(b'changed')
    result = c.execute_plan(tmp_path, plan, quiet)
    assert result['errors'] == 1 and result['moved'] == 0 and p.read_bytes() == b'changed'


def test_manual_plan_cannot_escape_or_rename(tmp_path):
    p = photo(tmp_path, e='.90')
    item = c.plan_sort(tmp_path, e_rules())[0]
    for target in (tmp_path.parent / 'escape' / p.name, tmp_path / 'nested' / 'new_name.fits', tmp_path / p.name):
        assert c.execute_plan(tmp_path, [replace(item, target=target)], quiet)['errors'] == 1
        assert p.exists()


def test_symlink_file_and_parent_not_followed(tmp_path):
    original = photo(tmp_path, e='.90')
    outside = tmp_path / 'outside'
    outside.mkdir()
    link = tmp_path / '离心率_大于0.80'
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip('symlink creation unavailable')
    plan = c.plan_sort(tmp_path, e_rules())
    assert plan[0].action == 'skip'
    assert not list(outside.iterdir()) and original.exists()


def test_destination_reparse_point_created_after_plan_rejected(tmp_path, monkeypatch):
    p = photo(tmp_path, e='.90')
    plan = c.plan_sort(tmp_path, e_rules())
    true_is_link = c._is_link
    monkeypatch.setattr(c, '_is_link', lambda path: path.name == '离心率_大于0.80' or true_is_link(path))
    result = c.execute_plan(tmp_path, plan, quiet)
    assert result['errors'] == 1 and p.exists()


def test_cancel_after_one_move_can_undo(tmp_path):
    for i in range(3):
        photo(tmp_path, e='.90', label=str(i))
    cancel = threading.Event()
    progress = []
    def update(done, total):
        progress.append((done, total))
        cancel.set()
    result = c.execute_plan(tmp_path, c.plan_sort(tmp_path, e_rules()), quiet, cancel.is_set, update)
    assert result['cancelled'] and result['moved'] == 1
    assert progress == [(1, 3)]
    assert c.undo_sort(tmp_path, quiet)['restored'] == 1
    assert len(list(tmp_path.glob('*.fits'))) == 3


def test_undo_last_batch_then_previous_batch(tmp_path):
    photo(tmp_path, e='.90', label='first')
    c.execute_plan(tmp_path, c.plan_sort(tmp_path, e_rules()), quiet)
    photo(tmp_path, e='.90', label='second')
    c.execute_plan(tmp_path, c.plan_sort(tmp_path, e_rules()), quiet)
    assert c.undo_sort(tmp_path, quiet)['restored'] == 1
    assert len(list(tmp_path.glob('*second*.fits'))) == 1
    assert c.undo_sort(tmp_path, quiet)['restored'] == 1
    assert len(list(tmp_path.glob('*.fits'))) == 2


def test_undo_conflict_and_changed_payload_preserved(tmp_path):
    p = photo(tmp_path, e='.90')
    plan = c.plan_sort(tmp_path, e_rules())
    c.execute_plan(tmp_path, plan, quiet)
    p.write_bytes(b'root occupant')
    assert c.undo_sort(tmp_path, quiet)['conflicts'] == 1
    assert p.read_bytes() == b'root occupant'
    p.unlink()
    plan[0].target.write_bytes(b'changed')
    assert c.undo_sort(tmp_path, quiet)['errors'] == 1
    assert not p.exists() and plan[0].target.read_bytes() == b'changed'


def test_undo_reconciles_writeahead_without_move_and_truncated_line(tmp_path):
    p = photo(tmp_path, e='.90')
    journal = tmp_path / c.JOURNAL
    append_event(journal, dict(event='sort_move', run='run', op='1', source=p.name,
                              target='folder/' + p.name, size=p.stat().st_size, sha256=fingerprint(p)))
    with journal.open('ab') as f:
        f.write(b'{partial')
    assert c.undo_sort(tmp_path, quiet)['skipped'] == 1
    assert c.undo_sort(tmp_path, quiet)['restored'] == 0
    assert p.exists()


def test_move_then_journal_failure_still_recoverable(tmp_path, monkeypatch):
    p = photo(tmp_path, e='.90')
    plan = c.plan_sort(tmp_path, e_rules())
    c.execute_plan(tmp_path, plan, quiet)
    real_append = c.append_event
    def broken(path, event):
        if event['event'] == 'sort_restored':
            raise OSError('disk full after restore')
        real_append(path, event)
    monkeypatch.setattr(c, 'append_event', broken)
    result = c.undo_sort(tmp_path, quiet)
    assert result['restored'] == 1 and result['errors'] == 1 and p.exists()
    monkeypatch.setattr(c, 'append_event', real_append)
    assert c.undo_sort(tmp_path, quiet)['skipped'] == 1
    assert c.undo_sort(tmp_path, quiet)['restored'] == 0


def test_untrusted_journal_path_never_moves_outside(tmp_path):
    p = photo(tmp_path, e='.90')
    append_event(tmp_path / c.JOURNAL, dict(event='sort_move', run='run', op='1', source=p.name,
                                          target='../outside/' + p.name, size=p.stat().st_size, sha256=fingerprint(p)))
    assert c.undo_sort(tmp_path, quiet)['errors'] == 1
    assert p.exists()


def test_repeat_sort_no_recursive_moves_and_empty_settings(tmp_path):
    photo(tmp_path, e='.90')
    assert c.plan_sort(tmp_path, c.SortSettings())[0].action == 'keep'
    c.execute_plan(tmp_path, c.plan_sort(tmp_path, e_rules()), quiet)
    assert c.plan_sort(tmp_path, e_rules()) == []
    assert c.execute_plan(tmp_path, [], quiet)['moved'] == 0


def test_writeahead_fails_before_move(tmp_path, monkeypatch):
    p = photo(tmp_path, e='.90')
    plan = c.plan_sort(tmp_path, e_rules())
    def broken(*args):
        raise OSError('journal disk full')
    monkeypatch.setattr(c, 'append_event', broken)
    result = c.execute_plan(tmp_path, plan, quiet)
    assert result['errors'] == 1 and result['moved'] == 0
    assert p.exists() and not plan[0].target.exists()


def test_failed_move_does_not_block_previous_batch_undo(tmp_path, monkeypatch):
    first = photo(tmp_path, e='.90', label='first')
    c.execute_plan(tmp_path, c.plan_sort(tmp_path, e_rules()), quiet)
    second = photo(tmp_path, e='.90', label='second')
    real_rename = c.safe_rename
    def broken(*args):
        raise PermissionError('locked source')
    monkeypatch.setattr(c, 'safe_rename', broken)
    result = c.execute_plan(tmp_path, c.plan_sort(tmp_path, e_rules()), quiet)
    assert result['errors'] == 1 and second.exists()
    monkeypatch.setattr(c, 'safe_rename', real_rename)
    assert c.undo_sort(tmp_path, quiet)['restored'] == 1
    assert first.exists() and second.exists()


def test_cancel_before_any_move_makes_no_journal(tmp_path):
    p = photo(tmp_path, e='.90')
    result = c.execute_plan(tmp_path, c.plan_sort(tmp_path, e_rules()), quiet, lambda: True)
    assert result['cancelled'] and not result['moved']
    assert p.exists() and not (tmp_path / c.JOURNAL).exists()


def test_actual_e_one_and_f_rules(tmp_path):
    path = tmp_path / 'FQ_F012.30_E1.00_N2000__x.fits'
    path.write_bytes(b'image')
    values = c.filename_metrics(path.name)
    assert values == {'F': 12.3, 'E': 1.0, 'N': 2000}
    plan = c.plan_sort(tmp_path, c.SortSettings([c.Rule('F', 10, None, folder='F_大于等于10')]))
    assert plan[0].action == 'move'


def test_temperature_numeric_rules_and_absent_temp(tmp_path):
    cold = photo(tmp_path, temp='-10.5', label='cold')
    hot = photo(tmp_path, temp='26', label='hot')
    absent = photo(tmp_path, temp=None, label='unknown')
    plan = c.plan_sort(tmp_path, c.SortSettings([c.Rule('temp', upper=0, folder='零下')]))
    results = {item.source: item.action for item in plan}
    assert results == {cold: 'move', hot: 'keep', absent: 'keep'}


@pytest.mark.parametrize('rule,expected', [
    (c.Rule('N', lower=1000), 'N_大于等于1000'),
    (c.Rule('N', upper=1000, include_upper=False), 'N_小于1000'),
    (c.Rule('N', 100, 190), 'N_100至190'),
    (c.Rule('N', 100, 190, False, True), 'N_大于100_小于等于190'),
    (c.Rule('N', 100, 190, True, False), 'N_大于等于100_小于190'),
    (c.Rule('N', 1000, 1000), 'N_等于1000'),
    (c.Rule('N'), 'N_全部'),
    (c.Rule('E', .8, 1, False, True), 'E_大于0.80'),
    (c.Rule('E', .6, .8), 'E_0.60至0.80'),
    (c.Rule('E', upper=.605), 'E_小于等于0.605'),
    (c.Rule('F', upper=3), 'F_小于等于3.00'),
    (c.Rule('F', upper=.0000001), 'F_小于等于0.0000001'),
    (c.Rule('temp', -10.5, 0, True, False), 'TEMP_大于等于-10.5_小于0'),
])
def test_automatic_folder_describes_exact_interval(rule, expected):
    assert c.automatic_folder(rule) == expected
    assert c._safe_component(expected)


def test_auto_folder_tracks_thresholds_but_custom_folder_is_preserved(tmp_path):
    photo(tmp_path, n=2000)
    rule = c.Rule('N', 100, 190, folder='N_100至190', auto_folder=True)
    rule.lower, rule.upper = 1000, 2000
    plan = c.plan_sort(tmp_path, c.SortSettings([rule]))
    assert plan[0].target.parent.name == 'N_1000至2000'
    rule.auto_folder = False
    rule.folder = '我选的照片'
    assert c.plan_sort(tmp_path, c.SortSettings([rule]))[0].target.parent.name == '我选的照片'
    rule.lower = 1900
    assert c.rule_folder(rule) == '我选的照片'


def test_auto_folder_ignores_old_label_and_rejects_unrepresentable_name():
    rule = c.Rule('N', lower=1000, folder='../unused legacy text', auto_folder=True)
    c.validate_settings(c.SortSettings([rule]))
    assert c.rule_folder(rule) == 'N_大于等于1000'
    with pytest.raises(ValueError):
        c.validate_settings(c.SortSettings([c.Rule('F', upper=1e-300, auto_folder=True)]))
    with pytest.raises(ValueError):
        c.validate_settings(c.SortSettings([replace(rule, auto_folder='yes')]))
    with pytest.raises(ValueError):
        c.validate_settings(c.SortSettings(mode='unknown'))


def nested_settings():
    return c.SortSettings([
        c.Rule('N', 1000, None, auto_folder=True),
        c.Rule('E', .8, 1, False, True, auto_folder=True),
        c.Rule('N', None, 1000, True, False, auto_folder=True),
        c.Rule('E', .6, .8, auto_folder=True),
    ], mode='nested')


def test_nested_cross_product_and_undo_preserve_every_photo(tmp_path):
    before = {}
    for n, e in [(999, '.79'), (1000, '.80'), (2000, '.81'), (800, '.90')]:
        p = photo(tmp_path, n=n, e=e, label=f'{n}-{e}')
        before[p.name] = p.read_bytes()
    settings = nested_settings()
    settings.temperature = True
    plan = c.plan_sort(tmp_path, settings)
    destinations = {(p.metrics['N'], p.metrics['E']): p.target.relative_to(tmp_path).parts[:-1] for p in plan}
    assert destinations == {
        (999, .79): ('N_小于1000', 'E_0.60至0.80', 'TEMP_26'),
        (1000, .80): ('N_大于等于1000', 'E_0.60至0.80', 'TEMP_26'),
        (2000, .81): ('N_大于等于1000', 'E_大于0.80', 'TEMP_26'),
        (800, .90): ('N_小于1000', 'E_大于0.80', 'TEMP_26'),
    }
    assert c.execute_plan(tmp_path, plan, quiet)['moved'] == 4
    assert c.undo_sort(tmp_path, quiet)['restored'] == 4
    assert {p.name: p.read_bytes() for p in tmp_path.glob('*.fits')} == before


def test_nested_hierarchy_uses_first_metric_occurrence_and_first_match(tmp_path):
    photo(tmp_path, n=2000, e='.80')
    settings = nested_settings()
    settings.rules.insert(0, c.Rule('E', .7, .9, folder='优先的 E 档'))
    settings.rules.append(c.Rule('N', 1000, 3000, folder='不重复匹配 N'))
    item = c.plan_sort(tmp_path, settings)[0]
    assert item.target.relative_to(tmp_path).parts[:-1] == ('优先的 E 档', 'N_大于等于1000')
    assert 'E 匹配第 1 条' in item.reason and 'N 匹配第 2 条' in item.reason
    settings.mode = 'priority'
    assert c.plan_sort(tmp_path, settings)[0].target.parent.name == '优先的 E 档'


def test_nested_unmatched_and_unknown_metrics_remain_distinguishable(tmp_path):
    known = photo(tmp_path, n=2000, e='.20')
    unknown = tmp_path / 'dark_-10C.fits'
    unknown.write_bytes(b'dark')
    settings = nested_settings()
    settings.rules.append(c.Rule('temp', upper=0, folder='低温'))
    plans = {p.source: p for p in c.plan_sort(tmp_path, settings)}
    assert plans[known].target.relative_to(tmp_path).parts[:-1] == ('N_大于等于1000', 'E_未命中', 'TEMP_未命中')
    assert plans[unknown].target.relative_to(tmp_path).parts[:-1] == ('N_无指标', 'E_无指标', '低温')
    assert 'E 未命中' in plans[known].reason and 'E 无指标' in plans[unknown].reason


def test_nested_no_match_stays_at_root_unless_temperature_enabled(tmp_path):
    p = photo(tmp_path, e='.20', n=500)
    settings = c.SortSettings([c.Rule('N', lower=1000, auto_folder=True),
                               c.Rule('E', lower=.8, auto_folder=True)], mode='nested')
    assert c.plan_sort(tmp_path, settings)[0].action == 'keep'
    settings.temperature = True
    assert c.plan_sort(tmp_path, settings)[0].target.parent.name == 'TEMP_26'
    settings.temperature = False
    settings.rules.reverse()
    assert c.plan_sort(tmp_path, settings)[0].source == p


def test_nested_collision_does_not_overwrite_and_other_photo_can_move(tmp_path):
    photo(tmp_path, n=2000, e='.90', label='first')
    photo(tmp_path, n=2000, e='.70', label='second')
    plan = c.plan_sort(tmp_path, nested_settings())
    target = plan[0].target
    target.parent.mkdir(parents=True)
    target.write_bytes(b'original occupant')
    result = c.execute_plan(tmp_path, plan, quiet)
    assert result['conflicts'] == 1 and result['moved'] == 1
    assert plan[0].source.exists() and target.read_bytes() == b'original occupant'
    assert c.undo_sort(tmp_path, quiet)['restored'] == 1


def test_result_callback_reports_actual_move_conflict_error_keep_and_skip(tmp_path):
    for i in range(5):
        photo(tmp_path, e='.90', label=str(i))
    plan = c.plan_sort(tmp_path, e_rules())
    plan[1].target.parent.mkdir()
    plan[1].target.write_bytes(b'occupant created after preview')
    plan[2].source.write_bytes(b'changed since preview')
    plan[3] = replace(plan[3], action='keep', reason='no match')
    plan[4] = replace(plan[4], action='skip', reason='unavailable')
    outcomes = []
    result = c.execute_plan(tmp_path, plan, quiet, result_callback=lambda item, action, reason: outcomes.append((item, action, reason)))
    assert [action for item, action, reason in outcomes] == ['moved', 'conflict', 'error', 'keep', 'skip']
    assert result == dict(moved=1, kept=1, skipped=1, conflicts=1, errors=1, cancelled=False)
    assert '已移到' in outcomes[0][2]


def test_result_callback_reports_remaining_cancelled_items(tmp_path):
    for i in range(3):
        photo(tmp_path, e='.90', label=str(i))
    stop = threading.Event()
    outcomes = []
    def callback(item, action, reason):
        outcomes.append(action)
        if action == 'moved':
            stop.set()
    result = c.execute_plan(tmp_path, c.plan_sort(tmp_path, e_rules()), quiet,
                            cancel=stop, result_callback=callback)
    assert outcomes == ['moved', 'cancelled', 'cancelled']
    assert result['moved'] == 1 and result['cancelled']
    assert c.undo_sort(tmp_path, quiet)['restored'] == 1


def test_result_callback_failure_cannot_relabel_successful_move(tmp_path):
    p = photo(tmp_path, e='.90')
    def callback(*args):
        raise RuntimeError('UI unavailable')
    result = c.execute_plan(tmp_path, c.plan_sort(tmp_path, e_rules()), quiet, result_callback=callback)
    assert result['moved'] == 1 and result['errors'] == 0 and not p.exists()
    assert c.undo_sort(tmp_path, quiet)['restored'] == 1
