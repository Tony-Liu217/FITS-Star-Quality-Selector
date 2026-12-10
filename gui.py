"""Native, dependency-free desktop interface for the FITS workflow."""
from __future__ import annotations

from dataclasses import asdict
import math
import os
from pathlib import Path
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import webbrowser

from classification import Rule, SortSettings, validate_settings, automatic_folder, rule_folder
from cpu_parallel import available_cpus, available_memory, ProcessingCancelled
from fits_quality import Config, VERSION
from gui_logic import (default_rules, load_preferences, save_preferences,
                       restore_sort_settings, serialize_settings, run_workflow)

PROFILES = {'均衡自动': 'balanced', '高性能自动': 'performance', '自定义并发': 'custom'}
METRICS = {'E · 离心率': 'E', 'N · 有效测量星数': 'N', 'F · 星点大小': 'F', '温度 · °C': 'temp'}
DEFAULT_RULE_UPPER = {'E': 0.8, 'N': 150, 'F': 3.4}
SORT_MODES = {'优先级分类（首条命中）': 'priority', '组合分类（按指标逐层）': 'nested'}
REPOSITORY_URL = 'https://github.com/Tony-Liu217/FITS-Star-Quality-Selector'


def number(value):
    return f'{value:g}' if value is not None else ''


def rule_text(rule):
    left = f'{number(rule.lower)} {"≤" if rule.include_lower else "<"} ' if rule.lower is not None else ''
    right = f' {"≤" if rule.include_upper else "<"} {number(rule.upper)}' if rule.upper is not None else ''
    return f'{left}{rule.metric}{right}'


class RuleDialog(tk.Toplevel):
    def __init__(self, parent, rule=None):
        super().__init__(parent)
        is_new_rule = rule is None
        self.title('编辑分类规则' if rule else '添加分类规则')
        self.resizable(False, False)
        self.transient(parent)
        self.result = None
        rule = rule or Rule('N', upper=DEFAULT_RULE_UPPER['N'], include_upper=False, auto_folder=True)
        self.metric = tk.StringVar(value=next((k for k, v in METRICS.items() if v == rule.metric), 'N · 有效测量星数'))
        self.lower = tk.StringVar(value=number(rule.lower))
        self.upper = tk.StringVar(value=number(rule.upper))
        self.inc_lower = tk.BooleanVar(value=rule.include_lower)
        self.inc_upper = tk.BooleanVar(value=rule.include_upper)
        self.auto_folder = tk.BooleanVar(value=rule.auto_folder)
        self.folder = tk.StringVar(value=rule_folder(rule))
        self._was_auto = rule.auto_folder
        self._custom_folder = rule.folder if not rule.auto_folder else ''
        frame = ttk.Frame(self, padding=22)
        frame.grid(sticky='nsew')
        ttk.Label(frame, text='按什么指标分类').grid(row=0, column=0, sticky='w', pady=8)
        ttk.Combobox(frame, textvariable=self.metric, values=list(METRICS), state='readonly', width=26).grid(row=0, column=1, columnspan=2, sticky='ew')
        for row, label, variable, inclusive in [(1, '下限（留空表示不限）', self.lower, self.inc_lower),
                                                (2, '上限（留空表示不限）', self.upper, self.inc_upper)]:
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', pady=8)
            ttk.Entry(frame, textvariable=variable, width=16).grid(row=row, column=1, padx=10)
            ttk.Checkbutton(frame, text='包含边界', variable=inclusive).grid(row=row, column=2, sticky='w')
        ttk.Checkbutton(frame, text='按条件自动生成目录名（随阈值更新）', variable=self.auto_folder).grid(row=3, column=0, columnspan=3, sticky='w', pady=8)
        ttk.Label(frame, text='目标子文件夹').grid(row=4, column=0, sticky='w', pady=8)
        self.folder_entry = ttk.Entry(frame, textvariable=self.folder, width=34)
        self.folder_entry.grid(row=4, column=1, columnspan=2, sticky='ew')
        ttk.Label(frame, text='取消自动命名后，可填写自己的目录名称。\n例：N ≥ 1000 → 下限 1000，勾选下限边界，上限留空。', style='Hint.TLabel').grid(row=5, column=0, columnspan=3, sticky='w', pady=15)
        bar = ttk.Frame(frame)
        bar.grid(row=6, column=0, columnspan=3, sticky='e')
        ttk.Button(bar, text='取消', command=self.destroy).pack(side='left', padx=5)
        ttk.Button(bar, text='保存规则', command=self.save, style='Accent.TButton').pack(side='left')
        self.bind('<Escape>', lambda _: self.destroy())
        self.bind('<Return>', lambda _: self.save())
        self.metric.trace_add('write', self.apply_metric_defaults if is_new_rule else self.update_folder)
        for variable in (self.lower, self.upper, self.inc_lower, self.inc_upper, self.auto_folder):
            variable.trace_add('write', self.update_folder)
        self.update_folder()
        self.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_reqwidth()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_reqheight()) // 2)
        self.geometry(f'+{x}+{y}')
        self.grab_set()
        self.focus_set()

    def apply_metric_defaults(self, *_):
        self.lower.set('')
        self.upper.set(number(DEFAULT_RULE_UPPER.get(METRICS[self.metric.get()])))
        self.inc_lower.set(True)
        self.inc_upper.set(False)

    def read_rule(self):
        return Rule(METRICS[self.metric.get()],
                    float(self.lower.get()) if self.lower.get().strip() else None,
                    float(self.upper.get()) if self.upper.get().strip() else None,
                    self.inc_lower.get(), self.inc_upper.get(), self.folder.get().strip(), self.auto_folder.get())

    def update_folder(self, *_):
        automatic = self.auto_folder.get()
        if automatic and not self._was_auto:
            self._custom_folder = self.folder.get()
        elif not automatic and self._was_auto and self._custom_folder:
            self.folder.set(self._custom_folder)
        self._was_auto = automatic
        self.folder_entry.configure(state='readonly' if automatic else 'normal')
        if automatic:
            try:
                rule = self.read_rule()
                validate_settings(SortSettings([rule]))
                self.folder.set(automatic_folder(rule))
            except (ValueError, TypeError, KeyError, OverflowError):
                self.folder.set('请先填写有效的数值范围')

    def save(self):
        try:
            rule = self.read_rule()
            validate_settings(SortSettings([rule]))
            rule.folder = rule_folder(rule)
            self.result = rule
            self.destroy()
        except (ValueError, TypeError) as exc:
            messagebox.showerror('请检查规则', str(exc), parent=self)


class FitsApp:
    def __init__(self, root, initial_folder=None):
        self.root = root
        self.root.title(f'FITS 星点筛选器 {VERSION}')
        self.root.geometry(f'{min(1160, root.winfo_screenwidth()-100)}x{min(830, root.winfo_screenheight()-100)}')
        self.root.minsize(900, 600)
        self.root.configure(bg='#f1f5f9')
        self.queue = queue.Queue()
        self.cancel = threading.Event()
        self.thread = None
        self.busy = False
        self.closing = False
        self.report = None
        self.started = 0
        self.task = ''
        self.sort_items = {}
        self.settings_changed = False
        prefs = load_preferences()
        base = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
        self.folder = tk.StringVar(value=str(initial_folder or prefs.get('folder') or base))
        self.max_stars = tk.StringVar(value=str(prefs.get('max_stars', 200)))
        self.profile = tk.StringVar(value=prefs.get('profile', '均衡自动'))
        if self.profile.get() not in PROFILES:
            self.profile.set('均衡自动')
        self.workers = tk.StringVar(value=str(prefs.get('workers', max(1, available_cpus() // 2))))
        self.memory = tk.StringVar(value=str(prefs.get('memory_percent', 50)))
        self.threshold = tk.StringVar(value=str(prefs.get('threshold', 5)))
        self.cfa = tk.StringVar(value=prefs.get('cfa', 'auto'))
        self.auto_sort = tk.BooleanVar(value=False)  # File moves always opt-in each launch.
        settings = restore_sort_settings(prefs['sort']) if isinstance(prefs.get('sort'), dict) else SortSettings(default_rules())
        self.rules = list(settings.rules)
        self.temperature = tk.BooleanVar(value=settings.temperature)
        self.temp_step = tk.StringVar(value=number(settings.temperature_step))
        self.sort_mode = tk.StringVar(value=next(k for k, v in SORT_MODES.items() if v == settings.mode))
        self.status = tk.StringVar(value='就绪 · 选择照片文件夹后开始')
        self.summary = tk.StringVar(value='尚未运行')
        self.resource_text = tk.StringVar(value=self.hardware_text())
        self._style()
        self._build()
        self.root.protocol('WM_DELETE_WINDOW', self.on_close)
        self.root.after(100, self.poll)

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', font=('Microsoft YaHei UI', 10), background='#f1f5f9', foreground='#172b40')
        style.configure('TFrame', background='#f1f5f9')
        style.configure('TLabel', background='#f1f5f9')
        style.configure('Hint.TLabel', foreground='#52677a', font=('Microsoft YaHei UI', 9))
        style.configure('Title.TLabel', font=('Microsoft YaHei UI', 20, 'bold'), foreground='#fff', background='#122a40')
        style.configure('Subtitle.TLabel', foreground='#bcd4e5', background='#122a40')
        style.configure('Header.TFrame', background='#122a40')
        style.configure('TButton', padding=(12, 7))
        style.configure('Footer.TButton', padding=(8, 3), font=('Microsoft YaHei UI', 9))
        style.configure('Accent.TButton', background='#087e8b', foreground='white')
        style.map('Accent.TButton', background=[('active', '#096773'), ('disabled', '#9db3be')])
        style.configure('TNotebook', tabmargins=(0, 4, 0, 0))
        style.configure('TNotebook.Tab', padding=(20, 10))
        style.map('TNotebook.Tab', background=[('selected', '#fff')])
        style.configure('Treeview', rowheight=28, background='white', fieldbackground='white')
        style.configure('Treeview.Heading', font=('Microsoft YaHei UI', 9, 'bold'), padding=7)
        style.map('Treeview', background=[('selected', '#d5ecf0')], foreground=[('selected', '#133a48')])
        style.configure('TProgressbar', background='#087e8b', troughcolor='#dbe4ec')

    def _build(self):
        head = ttk.Frame(self.root, style='Header.TFrame', padding=(22, 14))
        head.pack(fill='x')
        ttk.Label(head, text='FITS 星点筛选器', style='Title.TLabel').pack(side='left')
        ttk.Label(head, text='测量  →  比较  →  分类', style='Subtitle.TLabel').pack(side='right')
        main = ttk.Frame(self.root, padding=(20, 12))
        main.pack(fill='both', expand=True)
        location = ttk.Frame(main)
        location.pack(fill='x', pady=(0, 12))
        ttk.Label(location, text='照片文件夹').pack(side='left', padx=(0, 12))
        self.path_entry = ttk.Entry(location, textvariable=self.folder)
        self.path_entry.pack(side='left', fill='x', expand=True)
        self.browse_button = ttk.Button(location, text='选择文件夹…', command=self.browse)
        self.browse_button.pack(side='left', padx=8)
        ttk.Button(location, text='打开文件夹', command=self.open_folder).pack(side='left')
        self.tabs = ttk.Notebook(main)
        analysis_outer, self.analysis_tab = self.scroll_page()
        rules_outer, self.rules_tab = self.scroll_page()
        self.results_tab = ttk.Frame(self.tabs, padding=12)
        self.tabs.add(analysis_outer, text='1  分析设置')
        self.tabs.add(rules_outer, text='2  分类规则')
        self.tabs.add(self.results_tab, text='3  结果与日志')
        self._analysis_page()
        self._rules_page()
        self._results_page()
        bottom = ttk.Frame(main)
        bottom.pack(side='bottom', fill='x')
        footer = ttk.Frame(bottom)
        footer.pack(fill='x', pady=(12, 0))
        self.analyze_button = ttk.Button(footer, text='开始分析并标记', style='Accent.TButton', command=lambda: self.start('analyze'))
        self.analyze_button.pack(side='left')
        self.preview_button = ttk.Button(footer, text='只统计，不改名', command=lambda: self.start('preview'))
        self.preview_button.pack(side='left', padx=8)
        self.stop_button = ttk.Button(footer, text='停止', command=self.stop, state='disabled')
        self.stop_button.pack(side='left')
        self.report_button = ttk.Button(footer, text='打开最新报告', command=self.open_report, state='disabled')
        self.report_button.pack(side='right')
        ttk.Label(bottom, textvariable=self.status, style='Hint.TLabel').pack(fill='x', pady=(10, 4))
        self.progressbar = ttk.Progressbar(bottom, mode='determinate')
        self.progressbar.pack(fill='x')
        credits = ttk.Frame(bottom)
        credits.pack(fill='x', pady=(8, 0))
        ttk.Label(credits, text='作者 @Chen', style='Hint.TLabel').pack(side='left')
        links = ttk.Frame(credits)
        links.pack(side='right')
        ttk.Button(links, text='GitHub 仓库', style='Footer.TButton', cursor='hand2',
                   command=lambda: webbrowser.open(REPOSITORY_URL)).pack(side='left', padx=(0, 8))
        ttk.Button(links, text='遇到问题？到仓库反馈', style='Footer.TButton', cursor='hand2',
                   command=lambda: webbrowser.open(f'{REPOSITORY_URL}/issues')).pack(side='left')
        self.tabs.pack(fill='both', expand=True)

    def scroll_page(self):
        outer = ttk.Frame(self.tabs)
        canvas = tk.Canvas(outer, background='#f1f5f9', highlightthickness=0, width=1, height=1)
        scrollbar = ttk.Scrollbar(outer, orient='vertical', command=canvas.yview)
        scrollbar.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        inner = ttk.Frame(canvas, padding=16)
        window = canvas.create_window(0, 0, anchor='nw', window=inner)
        inner.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(window, width=event.width))
        def wheel(event):
            if self.tabs.select() != str(outer) or not str(event.widget).startswith(str(inner)):
                return
            if isinstance(event.widget, (ttk.Combobox, ttk.Spinbox, ttk.Entry, ttk.Treeview, tk.Text)):
                return
            if inner.winfo_reqheight() > canvas.winfo_height():
                canvas.yview_scroll(-int(event.delta / 120), 'units')
        self.root.bind_all('<MouseWheel>', wheel, add='+')
        return outer, inner

    def _analysis_page(self):
        page = self.analysis_tab
        ttk.Label(page, text='星点测量', font=('Microsoft YaHei UI', 13, 'bold')).pack(anchor='w')
        form = ttk.Frame(page)
        form.pack(fill='x', pady=(12, 8))
        ttk.Label(form, text='每张最多测量星数').grid(row=0, column=0, sticky='w', pady=8)
        ttk.Combobox(form, textvariable=self.max_stars, values=['200', '500', '1000', '2000', '5000'], width=12).grid(row=0, column=1, sticky='w', padx=14)
        ttk.Label(form, text='默认 200；可填 10–5000。N 是成功拟合数，可能小于此上限。', style='Hint.TLabel', wraplength=500).grid(row=0, column=2, sticky='w')
        ttk.Label(form, text='性能模式').grid(row=1, column=0, sticky='w', pady=8)
        self.profile_box = ttk.Combobox(form, textvariable=self.profile, values=list(PROFILES), state='readonly', width=12)
        self.profile_box.grid(row=1, column=1, padx=14, sticky='w')
        self.profile_box.bind('<<ComboboxSelected>>', lambda _: self.update_workers_state())
        ttk.Label(form, text='均衡兼顾日常使用；高性能允许使用全部可用逻辑处理器。', style='Hint.TLabel', wraplength=500).grid(row=1, column=2, sticky='w')
        ttk.Label(form, text='自定义并发照片数').grid(row=2, column=0, sticky='w', pady=8)
        self.worker_entry = ttk.Spinbox(form, textvariable=self.workers, from_=1, to=max(1, available_cpus()), width=10)
        self.worker_entry.grid(row=2, column=1, padx=14, sticky='w')
        ttk.Label(form, text='同时处理多少张照片；实际数量仍受 CPU、可用内存和照片数限制。', style='Hint.TLabel', wraplength=500).grid(row=2, column=2, sticky='w')
        ttk.Label(form, text='可用内存预算 %').grid(row=3, column=0, sticky='w', pady=8)
        ttk.Spinbox(form, textvariable=self.memory, from_=20, to=80, increment=5, width=10).grid(row=3, column=1, padx=14, sticky='w')
        ttk.Label(form, text='默认 50%，可设 20–80%；这是调度估计，不是系统强制内存上限。', style='Hint.TLabel', wraplength=500).grid(row=3, column=2, sticky='w')
        self.update_workers_state()
        ttk.Label(page, textvariable=self.resource_text, style='Hint.TLabel').pack(anchor='w', pady=(0, 12))
        advanced = ttk.Frame(page)
        advanced.pack(fill='x', pady=5)
        ttk.Label(advanced, text='检测信噪阈值').pack(side='left')
        ttk.Entry(advanced, textvariable=self.threshold, width=7).pack(side='left', padx=(10, 25))
        ttk.Label(advanced, text='拜耳阵列').pack(side='left')
        ttk.Combobox(advanced, textvariable=self.cfa, values=['auto', 'none', 'RGGB', 'BGGR', 'GRBG', 'GBRG'], state='readonly', width=8).pack(side='left', padx=10)
        ttk.Label(advanced, text='通常保持 5 / auto 即可', style='Hint.TLabel').pack(side='left', padx=10)
        ttk.Separator(page).pack(fill='x', pady=14)
        self.auto_check = ttk.Checkbutton(page, text='分析并标记完成后，自动按「分类规则」移动照片', variable=self.auto_sort)
        self.auto_check.pack(anchor='w')
        ttk.Label(page, text='只扫描所选文件夹这一层。F 越小通常星点越紧，E 越小越圆；请结合原图判断。\n提高星数上限会增加耗时，也可能改变样本构成；不同上限的 N 不宜直接比较。', style='Hint.TLabel').pack(anchor='w', pady=10)

    def _rules_page(self):
        page = self.rules_tab
        mode_bar = ttk.Frame(page)
        mode_bar.pack(fill='x', pady=(0, 6))
        ttk.Label(mode_bar, text='分类方式').pack(side='left', padx=(0, 12))
        ttk.Combobox(mode_bar, textvariable=self.sort_mode, values=list(SORT_MODES), state='readonly', width=27).pack(side='left')
        self.mode_hint = tk.StringVar()
        self.layer_hint = tk.StringVar()
        ttk.Label(page, textvariable=self.mode_hint, style='Hint.TLabel', wraplength=950).pack(anchor='w')
        ttk.Label(page, textvariable=self.layer_hint, foreground='#087e8b').pack(anchor='w', pady=(2, 5))
        ttk.Label(page, text='E / F / N 读取文件名；E、F 使用两位小数。双击规则编辑，自动目录名随阈值更新。', style='Hint.TLabel').pack(anchor='w', pady=(0, 6))
        self.sort_mode.trace_add('write', lambda *_: self.update_mode_hint())
        self.temperature.trace_add('write', lambda *_: self.update_mode_hint())
        actions = ttk.Frame(page)
        actions.pack(fill='x', pady=(2, 8))
        self.sort_buttons = []
        for text, task in [('预览分类', 'sort_preview'), ('执行分类', 'sort'), ('撤销最近一次分类', 'undo_sort'), ('恢复本层原文件名', 'undo_names')]:
            button = ttk.Button(actions, text=text, command=lambda t=task: self.start(t))
            button.pack(side='left', padx=(0, 7))
            self.sort_buttons.append(button)
        frame = ttk.Frame(page)
        frame.pack(fill='both', expand=True)
        self.rule_table = ttk.Treeview(frame, columns=('priority', 'condition', 'folder'), show='headings', height=4, selectmode='browse')
        for key, title, width in [('priority', '顺序', 60), ('condition', '条件', 240), ('folder', '移动到子文件夹', 340)]:
            self.rule_table.heading(key, text=title)
            self.rule_table.column(key, width=width, stretch=key != 'priority')
        self.rule_table.pack(side='left', fill='both', expand=True)
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.rule_table.yview)
        scroll.pack(side='right', fill='y')
        self.rule_table.configure(yscrollcommand=scroll.set)
        self.rule_table.bind('<Double-1>', lambda _: self.edit_rule())
        buttons = ttk.Frame(page)
        buttons.pack(fill='x', pady=8)
        self.rule_buttons = []
        for label, command in [('添加规则', self.add_rule), ('编辑', self.edit_rule), ('删除', self.delete_rule),
                               ('上移', lambda: self.move_rule(-1)), ('下移', lambda: self.move_rule(1)),
                               ('恢复脚本预设', self.reset_rules)]:
            button = ttk.Button(buttons, text=label, command=command)
            button.pack(side='left', padx=(0, 5))
            self.rule_buttons.append(button)
        temp = ttk.Frame(page)
        temp.pack(fill='x', pady=7)
        self.temp_check = ttk.Checkbutton(temp, text='再按温度分组', variable=self.temperature)
        self.temp_check.pack(side='left')
        ttk.Label(temp, text='温度分档步长 °C').pack(side='left', padx=(20, 8))
        ttk.Entry(temp, textvariable=self.temp_step, width=7).pack(side='left')
        ttk.Label(temp, text='0 = 每个温度一组；5 = [0,5)、[5,10)…', style='Hint.TLabel').pack(side='left', padx=10)
        ttk.Label(page, text='温度读取文件名末尾的 _26C / _-10.5C；输出 TEMP_26 等目录。\n同时启用时，温度目录位于规则目录下；只有温度分类时可清空规则。', style='Hint.TLabel').pack(anchor='w', pady=4)
        self.refresh_rules()

    def _results_page(self):
        ttk.Label(self.results_tab, textvariable=self.summary, font=('Microsoft YaHei UI', 10, 'bold')).pack(anchor='w', pady=(0, 8))
        self.result_tabs = ttk.Notebook(self.results_tab)
        self.result_tabs.pack(fill='both', expand=True)
        measurements = ttk.Frame(self.result_tabs)
        sorting = ttk.Frame(self.result_tabs)
        logging = ttk.Frame(self.result_tabs)
        self.result_tabs.add(measurements, text='测量结果')
        self.result_tabs.add(sorting, text='分类去向')
        self.result_tabs.add(logging, text='运行日志')
        self.results = self.make_table(measurements, [('name', '文件名', 440), ('F', 'F · 像素', 90), ('E', 'E', 70), ('N', 'N', 70), ('status', '状态 / 操作', 180)])
        self.sort_results = self.make_table(sorting, [('name', '文件名', 370), ('action', '状态', 90), ('destination', '目标子目录', 330), ('reason', '说明', 280)])
        self.logs = tk.Text(logging, wrap='word', font=('Microsoft YaHei UI', 9), bg='#fff', fg='#294258', relief='flat', state='disabled', height=8)
        self.logs.pack(side='left', fill='both', expand=True)
        scroll = ttk.Scrollbar(logging, command=self.logs.yview)
        scroll.pack(side='right', fill='y')
        self.logs.configure(yscrollcommand=scroll.set)

    def make_table(self, parent, columns):
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        tree = ttk.Treeview(parent, columns=[c[0] for c in columns], show='headings')
        for key, label, width in columns:
            tree.heading(key, text=label, command=lambda k=key, t=tree: self.sort_column(t, k))
            tree.column(key, width=width, minwidth=65)
        tree.grid(row=0, column=0, sticky='nsew')
        vs = ttk.Scrollbar(parent, orient='vertical', command=tree.yview)
        vs.grid(row=0, column=1, sticky='ns')
        hs = ttk.Scrollbar(parent, orient='horizontal', command=tree.xview)
        hs.grid(row=1, column=0, sticky='ew')
        tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        return tree

    def sort_column(self, tree, key, descending=False):
        def value(item):
            raw = tree.set(item, key)
            try:
                return (0, float(raw))
            except ValueError:
                return (1, raw.casefold())
        for i, item in enumerate(sorted(tree.get_children(), key=value, reverse=descending)):
            tree.move(item, '', i)
        tree.heading(key, command=lambda: self.sort_column(tree, key, not descending))

    def hardware_text(self):
        ram = available_memory()
        return f'本机可用逻辑处理器：{available_cpus()}  ·  当前可用内存：{ram/1024**3:.1f} GB' if ram else f'本机可用逻辑处理器：{available_cpus()}  ·  内存信息不可用，将采用单进程'

    def update_workers_state(self):
        self.worker_entry.configure(state='normal' if self.profile.get() == '自定义并发' and not self.busy else 'disabled')

    def browse(self):
        folder = filedialog.askdirectory(title='选择 FITS 照片所在文件夹', initialdir=self.folder.get() if Path(self.folder.get()).is_dir() else None)
        if folder:
            self.folder.set(folder)

    def open_folder(self):
        try:
            path = Path(self.folder.get()).resolve(strict=True)
            if not path.is_dir():
                raise ValueError('请选择文件夹')
            os.startfile(str(path))
        except Exception as exc:
            messagebox.showerror('无法打开文件夹', str(exc), parent=self.root)

    def open_report(self):
        if self.report:
            try:
                os.startfile(str(self.report))
            except OSError as exc:
                messagebox.showerror('无法打开报告', str(exc), parent=self.root)

    def refresh_rules(self):
        self.rule_table.delete(*self.rule_table.get_children())
        for i, rule in enumerate(self.rules):
            self.rule_table.insert('', 'end', iid=str(i), values=(i+1, rule_text(rule), rule_folder(rule)))
        self.update_mode_hint()

    def update_mode_hint(self):
        if SORT_MODES[self.sort_mode.get()] == 'priority':
            self.mode_hint.set('从上到下只采用首条命中规则；N 与 E 同时命中时，靠前者决定去向。')
            self.layer_hint.set('未命中任何规则的照片留在原处；温度分组可继续移动带温度的照片。')
        else:
            metrics = list(dict.fromkeys('温度' if r.metric.lower() in ('temp', 'temperature', '温度') else r.metric.upper() for r in self.rules))
            if self.temperature.get():
                metrics.append('逐温度/温度区间')
            self.mode_hint.set('各指标分别选档后逐层归类；同一指标有重叠范围时采用靠前规则。上移/下移可调整层级。')
            self.layer_hint.set('层级：' + (' → '.join(metrics) or '无分类规则') + '；部分命中时，其他指标单列为“未命中”或“无指标”。')

    def selected_rule(self):
        chosen = self.rule_table.selection()
        return int(chosen[0]) if chosen else None

    def add_rule(self):
        if self.busy:
            return
        dialog = RuleDialog(self.root)
        self.root.wait_window(dialog)
        if dialog.result:
            self.rules.append(dialog.result)
            self.refresh_rules()

    def edit_rule(self):
        index = self.selected_rule()
        if self.busy or index is None:
            return
        dialog = RuleDialog(self.root, self.rules[index])
        self.root.wait_window(dialog)
        if dialog.result:
            self.rules[index] = dialog.result
            self.refresh_rules()

    def delete_rule(self):
        index = self.selected_rule()
        if not self.busy and index is not None:
            self.rules.pop(index)
            self.refresh_rules()

    def move_rule(self, step):
        index = self.selected_rule()
        if not self.busy and index is not None and 0 <= index+step < len(self.rules):
            self.rules[index], self.rules[index+step] = self.rules[index+step], self.rules[index]
            self.refresh_rules()
            self.rule_table.selection_set(str(index+step))

    def reset_rules(self):
        if not self.busy:
            self.rules = default_rules()
            self.refresh_rules()

    def collect(self, task):
        folder = Path(self.folder.get().strip()).expanduser().resolve(strict=True)
        if not folder.is_dir():
            raise ValueError('请选择照片所在文件夹')
        if task in ('undo_sort', 'undo_names'):
            return folder, Config(), {}, SortSettings()
        settings = SortSettings()
        if task in ('sort', 'sort_preview') or task == 'analyze' and self.auto_sort.get():
            settings = SortSettings(list(self.rules), self.temperature.get(),
                                    float(self.temp_step.get()) if self.temperature.get() else 0,
                                    mode=SORT_MODES[self.sort_mode.get()])
            validate_settings(settings)
        if task in ('sort', 'sort_preview'):
            return folder, Config(), {}, settings
        stars, threshold = int(self.max_stars.get()), float(self.threshold.get())
        if not 10 <= stars <= 5000 or not math.isfinite(threshold) or threshold <= 0:
            raise ValueError('星点上限需要在 10–5000 之间，检测阈值需要大于 0')
        cpus = int(self.workers.get()) if self.profile.get() == '自定义并发' else 1
        memory = int(self.memory.get())
        if cpus < 1 or not 20 <= memory <= 80:
            raise ValueError('并发照片数至少为 1，内存预算在 20–80% 之间')
        perf = dict(workers=cpus if self.profile.get() == '自定义并发' else 0,
                    profile=PROFILES[self.profile.get()], memory_fraction=memory / 100)
        return folder, Config(max_stars=stars, threshold=threshold, cfa=self.cfa.get()), perf, settings

    def persist(self):
        value = dict(folder=self.folder.get(), max_stars=self.max_stars.get(), profile=self.profile.get(),
                     workers=self.workers.get(), memory_percent=self.memory.get(), threshold=self.threshold.get(), cfa=self.cfa.get(),
                     sort=serialize_settings(SortSettings(self.rules, self.temperature.get(), float(self.temp_step.get()),
                                                          mode=SORT_MODES[self.sort_mode.get()])))
        save_preferences(value)

    def start(self, task):
        if self.busy:
            return
        try:
            folder, config, performance, settings = self.collect(task)
        except (ValueError, OSError, KeyError) as exc:
            messagebox.showerror('请检查设置', str(exc), parent=self.root)
            return
        try:
            self.persist()
        except (ValueError, OSError) as exc:
            self.append_log(f'设置未能保存，本次仍可运行：{exc}')
        self.busy = True
        self.task = task
        self.cancel.clear()
        self.started = time.monotonic()
        self.summary.set('正在处理…')
        self.progressbar.configure(value=0, maximum=1)
        self.status.set('正在准备…')
        self.set_busy(True)
        self.tabs.select(self.results_tab)
        if task in ('analyze', 'preview'):
            self.results.delete(*self.results.get_children())
            self.sort_results.delete(*self.sort_results.get_children())
            self.result_tabs.select(0)
        elif task.startswith('sort'):
            self.result_tabs.select(1)
        else:
            self.sort_results.delete(*self.sort_results.get_children())
            self.sort_items = {}
            self.result_tabs.select(2)
        self.append_log(f'\n—— {time.strftime("%H:%M:%S")} · {folder} ——')
        if task in ('analyze', 'preview'):
            self.append_log(f'每张星数上限：{config.max_stars}；检测阈值：{config.threshold:g}；拜耳阵列：{config.cfa}')
        auto_sort = self.auto_sort.get()
        def work():
            error = None
            try:
                run_workflow(task, folder, config, performance, settings, auto_sort=auto_sort,
                             emit=lambda kind, value: self.queue.put((kind, value)), cancel=self.cancel)
            except ProcessingCancelled:
                self.queue.put(('cancelled', None))
            except Exception as exc:
                error = str(exc)
                self.queue.put(('error', error))
            finally:
                self.queue.put(('finished', error))
        self.thread = threading.Thread(target=work, name='FITS-workflow', daemon=True)
        self.thread.start()

    def set_busy(self, busy):
        # Keep all visible settings consistent with the frozen task snapshot.
        if busy:
            self.input_states = []
            def freeze(parent):
                for child in parent.winfo_children():
                    if isinstance(child, (ttk.Entry, ttk.Combobox, ttk.Spinbox, ttk.Checkbutton)):
                        self.input_states.append((child, child.cget('state')))
                        child.configure(state='disabled')
                    freeze(child)
            freeze(self.analysis_tab)
            freeze(self.rules_tab)
        else:
            for widget, state in getattr(self, 'input_states', []):
                widget.configure(state=state)
        for widget in [self.analyze_button, self.preview_button, self.browse_button, self.path_entry,
                       self.auto_check, self.temp_check, *self.rule_buttons, *self.sort_buttons]:
            widget.configure(state='disabled' if busy else 'normal')
        self.profile_box.configure(state='disabled' if busy else 'readonly')
        self.stop_button.configure(state='normal' if busy and self.task != 'undo_names' else 'disabled')
        self.update_workers_state()

    def stop(self):
        if self.busy:
            self.cancel.set()
            self.status.set('正在停止；当前文件操作结束后保留已完成结果…')
            self.stop_button.configure(state='disabled')

    def append_log(self, text):
        self.logs.configure(state='normal')
        self.logs.insert('end', str(text)+'\n')
        if int(self.logs.index('end-1c').split('.')[0]) > 6000:
            self.logs.delete('1.0', '1000.0')
        self.logs.see('end')
        self.logs.configure(state='disabled')

    def poll(self):
        for _ in range(200):
            try:
                kind, value = self.queue.get_nowait()
            except queue.Empty:
                break
            if kind == 'log':
                self.append_log(value)
            elif kind == 'progress':
                done, total = value
                self.progressbar.configure(maximum=max(1, total), value=done)
                if not self.cancel.is_set():
                    self.status.set(f'已处理 {done} / {total}  ·  用时 {time.monotonic()-self.started:.0f} 秒')
            elif kind == 'row':
                labels = {'OK': '测量可用', 'REVIEW': '待检查', 'ERROR': '读取/测量失败', 'DEFERRED': '待重试', 'SKIP': '校准帧跳过'}
                action = {'preview': '仅统计', 'renamed': '已标记', 'unchanged': '原名保留', 'rename_failed': '改名失败'}.get(value['action'], '')
                self.results.insert('', 'end', values=(value['current_name'],
                    f"{value['fwhm']:.2f}" if value['fwhm'] is not None else '',
                    f"{value['eccentricity']:.2f}" if value['eccentricity'] is not None else '',
                    value['stars'], labels.get(value['status'], value['status']) + ' ' + action))
            elif kind == 'resources':
                self.resource_text.set(f"本次实际并发：{value['workers']} 张  ·  单任务估计内存：{value['peak_bytes']/1024**3:.2f} GB")
                self.append_log(self.resource_text.get())
                self.status.set(f"正在测量 · 实际并发 {value['workers']} 张；首批完成后更新进度")
            elif kind == 'report':
                self.report = value
                self.report_button.configure(state='normal')
            elif kind == 'analysis_done':
                self.summary.set(f"分析 {value['total']} 张 · 测量可用 {value['ok']} · 待检查 {value['review']} · 操作失败/待重试 {value['failed']}")
            elif kind == 'sort_plan':
                self.sort_results.delete(*self.sort_results.get_children())
                self.sort_items = {}
                counts = {}
                for item in value:
                    counts[item.action] = counts.get(item.action, 0)+1
                    destination = str(item.target.parent.relative_to(item.source.parent)) if item.target else '原处'
                    self.sort_items[str(item.source)] = self.sort_results.insert('', 'end', values=(item.source.name,
                        {'move':'待移动', 'keep':'保留', 'skip':'跳过', 'conflict':'冲突'}.get(item.action,item.action), destination, item.reason))
                text = f"分类计划：移动 {counts.get('move',0)} · 保留 {counts.get('keep',0)} · 跳过 {counts.get('skip',0)} · 冲突 {counts.get('conflict',0)}"
                self.summary.set(text)
                self.append_log(text)
                if self.task == 'sort_preview':
                    self.append_log('预览结束，照片未移动；可返回分类规则页调整或执行。')
            elif kind == 'sort_item':
                source, action, reason = value
                item_id = self.sort_items.get(source)
                if item_id and self.sort_results.exists(item_id):
                    self.sort_results.set(item_id, 'action', {'moved': '已移动', 'keep': '保留', 'skip': '跳过',
                                          'conflict': '冲突', 'error': '失败', 'cancelled': '未执行'}.get(action, action))
                    self.sort_results.set(item_id, 'reason', reason)
            elif kind in ('sort_done', 'undo_done'):
                text = (f"分类：已移动 {value.get('moved',0)}" if kind == 'sort_done' else f"撤销：已恢复 {value.get('restored',value.get('moved',0))}")
                text += f" · 冲突 {value.get('conflicts',0)} · 失败 {value.get('errors',0)}"
                if value.get('cancelled'):
                    text += ' · 已停止'
                self.summary.set(text)
                self.append_log(text)
                if kind == 'sort_done':
                    self.finish_sort_rows()
            elif kind == 'names_done':
                self.summary.set(f'原名恢复：{value[0]} 张 · 冲突或异常 {value[1]} 张；已分类的照片请先撤销分类')
            elif kind == 'phase':
                self.status.set(value)
                self.append_log(value)
            elif kind == 'cancelled':
                self.summary.set('已停止；已完成的报告、标记和分类记录已保留')
                self.append_log(self.summary.get())
            elif kind == 'error':
                self.summary.set('未全部完成：'+value)
                self.append_log('错误：'+value)
                self.finish_sort_rows()
            elif kind == 'finished':
                self.busy = False
                self.set_busy(False)
                self.status.set(f'{"已停止" if self.cancel.is_set() else "运行结束"} · 用时 {time.monotonic()-self.started:.1f} 秒')
                if self.closing:
                    self.root.destroy()
                    return
        self.root.after(100, self.poll)

    def finish_sort_rows(self):
        for item_id in self.sort_results.get_children():
            if self.sort_results.set(item_id, 'action') == '待移动':
                self.sort_results.set(item_id, 'action', '未执行')
                self.sort_results.set(item_id, 'reason', '本次没有执行此文件的移动')

    def on_close(self):
        if self.busy:
            self.closing = True
            self.stop()
        else:
            try:
                self.persist()
            except (ValueError, OSError):
                pass
            self.root.destroy()


def main(initial_folder=None):
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    FitsApp(root, initial_folder)
    root.mainloop()
    return 0
