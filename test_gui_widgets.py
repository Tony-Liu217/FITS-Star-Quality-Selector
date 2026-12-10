"""Regressions for interval editing and displayed classification outcomes."""
from pathlib import Path
import tkinter as tk

import pytest

import gui
from classification import PlanItem, Rule


@pytest.fixture(scope='module')
def tk_session():
    window = tk.Tk()
    window.withdraw()
    yield window
    window.destroy()


@pytest.fixture
def root(tk_session):
    # Production has one Tk interpreter; isolate widgets rather than repeatedly
    # loading/unloading the process-global Tcl/Tk runtime on Windows.
    yield tk_session
    for callback in tk_session.tk.call('after', 'info'):
        tk_session.after_cancel(callback)
    for child in tk_session.winfo_children():
        child.destroy()


def test_new_rule_defaults_follow_selected_metric(root):
    dialog = gui.RuleDialog(root)
    assert dialog.read_rule().metric == 'N'
    assert dialog.lower.get() == '' and dialog.upper.get() == '150'
    assert dialog.folder.get() == 'N_＜150'
    dialog.lower.set('12')
    dialog.inc_upper.set(True)
    for metric, expected_upper, expected_folder in [
        ('E', '0.8', 'E_＜0.80'),
        ('F', '3.4', 'F_＜3.40'),
        ('temp', '', 'TEMP_全部'),
        ('N', '150', 'N_＜150'),
    ]:
        dialog.metric.set(next(label for label, key in gui.METRICS.items() if key == metric))
        assert dialog.lower.get() == ''
        assert dialog.upper.get() == expected_upper
        assert not dialog.inc_upper.get()
        assert dialog.folder.get() == expected_folder


def test_editing_threshold_updates_automatic_destination(root):
    dialog = gui.RuleDialog(root, Rule('N', 100, 190, folder='N_100至190', auto_folder=True))
    assert dialog.lower.get() == '100' and dialog.upper.get() == '190'
    assert dialog.folder.get() == 'N_≥100_≤190'
    dialog.upper.set('')
    dialog.lower.set('1000')
    assert dialog.folder.get() == 'N_≥1000'
    dialog.inc_lower.set(False)
    assert dialog.folder.get() == 'N_＞1000'
    dialog.lower.set('invalid')
    assert '有效' in dialog.folder.get()
    dialog.lower.set('2000')
    dialog.save()
    assert dialog.result.auto_folder and dialog.result.folder == 'N_＞2000'


def test_custom_name_remains_custom_when_bounds_change(root):
    dialog = gui.RuleDialog(root, Rule('E', .6, .8, folder='需要人工回看'))
    dialog.upper.set('0.9')
    assert dialog.folder.get() == '需要人工回看'
    dialog.auto_folder.set(True)
    assert dialog.folder.get() == 'E_≥0.60_≤0.90'
    dialog.auto_folder.set(False)
    assert dialog.folder.get() == '需要人工回看'
    dialog.save()
    assert not dialog.result.auto_folder


def test_combination_mode_and_actual_file_states_are_visible(root, monkeypatch, tmp_path):
    monkeypatch.setattr(gui, 'load_preferences', lambda: {})
    app = gui.FitsApp(root, tmp_path)
    app.sort_mode.set('组合分类（按指标逐层）')
    app.rules = [Rule('N', lower=1000, auto_folder=True), Rule('E', .8, 1, False, True, auto_folder=True)]
    app.refresh_rules()
    assert 'N → E' in app.layer_hint.get()
    assert app.collect('sort_preview')[3].mode == 'nested'
    source = tmp_path / 'FQ_F003.00_E0.90_N2000__synthetic.fits'
    target = tmp_path / 'N_≥1000' / 'E_＞0.80' / source.name
    plan = PlanItem(source, target, 'move', '组合预览')
    app.task = 'sort'
    app.queue.put(('sort_plan', [plan]))
    app.queue.put(('sort_item', (str(source), 'moved', '移动已完成')))
    app.queue.put(('sort_done', dict(moved=1, conflicts=0, errors=0)))
    app.poll()
    row_id = app.sort_items[str(source)]
    assert app.sort_results.set(row_id, 'action') == '已移动'
    assert app.sort_results.set(row_id, 'destination') == str(target.parent.relative_to(tmp_path))


def test_cancelled_rows_are_not_left_as_pending_moves(root, monkeypatch, tmp_path):
    monkeypatch.setattr(gui, 'load_preferences', lambda: {})
    app = gui.FitsApp(root, tmp_path)
    source = tmp_path / 'pending.fits'
    app.task = 'sort'
    app.queue.put(('sort_plan', [PlanItem(source, tmp_path/'N'/source.name, 'move', 'planned')]))
    app.queue.put(('sort_item', (str(source), 'cancelled', '已停止')))
    app.queue.put(('sort_done', dict(moved=0, conflicts=0, errors=0, cancelled=True)))
    app.poll()
    assert app.sort_results.set(app.sort_items[str(source)], 'action') == '未执行'
