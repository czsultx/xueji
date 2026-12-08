import ctypes
from datetime import datetime, timedelta
import os
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

_DARK_BG = '#0D1117'
_DARK_PANEL = '#141A24'
_DARK_SURFACE = '#1D2534'
_DARK_BORDER = '#2B364B'
_DARK_TEXT = '#ECF1F9'
_DARK_MUTED = '#8A97AC'
_DARK_SELECT_BG = '#263459'


def _set_tk_dark_titlebar(window):
    if os.name != 'nt':
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        val = ctypes.c_int(1)
        dwm = ctypes.windll.dwmapi
        for attr in (20, 19):
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except (OSError, AttributeError, tk.TclError):
        pass


class Form(tk.Toplevel):
    """Small keyboard-accessible modal form, built before grabbing focus (auto-inherits dark cinema theme)."""
    def __init__(self, parent, title, *, dark=None):
        super().__init__(parent)
        self.withdraw()
        self.dark = bool(getattr(parent, 'is_dark_theme', False)) if dark is None else bool(dark)
        self.title(title)
        self.transient(parent)
        self.resizable(False, False)
        self.result = None
        if self.dark:
            self.configure(bg=_DARK_BG)
        self._s_frame = 'Player.TFrame' if self.dark else 'TFrame'
        self._s_label = 'Player.TLabel' if self.dark else 'TLabel'
        self._s_heading = 'Player.Heading.TLabel' if self.dark else 'Heading.TLabel'
        self._s_muted = 'Player.DockMuted.TLabel' if self.dark else 'Muted.TLabel'
        self._s_entry = 'Player.TEntry' if self.dark else 'TEntry'
        self._s_btn = 'Player.TButton' if self.dark else 'TButton'
        self._s_primary = 'Player.Primary.TButton' if self.dark else 'Primary.TButton'
        self._s_scroll = 'Player.Vertical.TScrollbar' if self.dark else 'Vertical.TScrollbar'
        self.body = ttk.Frame(self, padding=24, style=self._s_frame)
        self.body.pack(fill='both', expand=True)
        self.bind('<Escape>', lambda _: self.destroy())
        self.protocol('WM_DELETE_WINDOW', self.destroy)

    def finish(self, first=None, submit_on_return=True, confirm_text='确定'):
        buttons = ttk.Frame(self.body, style=self._s_frame)
        buttons.pack(fill='x', pady=(22, 0))
        ttk.Button(buttons, text=confirm_text, style=self._s_primary, command=self.submit).pack(side='right')
        ttk.Button(buttons, text='取消', style=self._s_btn, command=self.destroy).pack(side='right', padx=(0, 10))
        if submit_on_return:
            self.bind('<Return>', lambda _: self.submit())
        self.update_idletasks()
        if self.dark:
            _set_tk_dark_titlebar(self)
        x = self.master.winfo_rootx() + max(0, (self.master.winfo_width() - self.winfo_reqwidth()) // 2)
        y = self.master.winfo_rooty() + max(0, (self.master.winfo_height() - self.winfo_reqheight()) // 2)
        self.geometry(f'+{x}+{y}')
        self.deiconify()
        self.grab_set()
        if first is not None:
            first.focus_set()
        self.wait_window()

    def submit(self):
        raise NotImplementedError


class SourceDialog(Form):
    def __init__(self, parent, source=None):
        super().__init__(parent, '编辑资料源' if source else '添加资料源')
        self.name_var = tk.StringVar(value=source['name'] if source else '')
        self.root_var = tk.StringVar(value=source['root'] if source else '')
        self.scan_var = tk.BooleanVar(value=not bool(source))
        ttk.Label(self.body, text='为一块硬盘，建立一份长期目录', style='Heading.TLabel').pack(anchor='w')
        ttk.Label(self.body, text='存档保存在本机，断开硬盘也能继续整理。', style='Muted.TLabel').pack(anchor='w', pady=(6, 20))
        ttk.Label(self.body, text='资料源名称').pack(anchor='w')
        name = ttk.Entry(self.body, textvariable=self.name_var, width=52)
        name.pack(fill='x', pady=(6, 16))
        ttk.Label(self.body, text='根目录（可直接输入离线硬盘的路径）').pack(anchor='w')
        row = ttk.Frame(self.body)
        row.pack(fill='x', pady=(6, 8))
        ttk.Entry(row, textvariable=self.root_var, width=43).pack(side='left', fill='x', expand=True)
        ttk.Button(row, text='浏览…', command=self.browse).pack(side='right', padx=(8, 0))
        ttk.Label(self.body, text='例如 E:\\学习资料。换盘符时，只需修改这里。', style='Muted.TLabel').pack(anchor='w')
        if source is None:
            ttk.Checkbutton(self.body, text='创建后立即扫描视频（需要接入硬盘）', variable=self.scan_var).pack(anchor='w', pady=(18, 0))
        self.finish(name)

    def browse(self):
        value = filedialog.askdirectory(parent=self, title='选择资料源根目录')
        if value:
            self.root_var.set(value)
            if not self.name_var.get().strip():
                from pathlib import Path
                self.name_var.set(Path(value).name or '学习硬盘')

    def submit(self):
        from .paths import normalize_root
        try:
            root = normalize_root(self.root_var.get())
            name = self.name_var.get().strip()
            if not name:
                raise ValueError('请填写资料源名称。')
            self.result = (name, root, self.scan_var.get())
            self.destroy()
        except ValueError as exc:
            messagebox.showwarning('检查输入', str(exc), parent=self)


class TextDialog(Form):
    def __init__(self, parent, title, prompt, initial='', *, dark=None):
        super().__init__(parent, title, dark=dark)
        ttk.Label(self.body, text=prompt, wraplength=460, style=self._s_label).pack(anchor='w', pady=(0, 12))
        self.value = tk.StringVar(value=initial)
        entry = ttk.Entry(self.body, textvariable=self.value, width=52, style=self._s_entry)
        entry.pack(fill='x')
        entry.selection_range(0, 'end')
        self.finish(entry)

    def submit(self):
        if not self.value.get().strip():
            messagebox.showwarning('检查输入', '内容不能为空。', parent=self)
            return
        self.result = self.value.get().strip()
        self.destroy()


class IntegerDialog(Form):
    def __init__(self, parent, title, prompt, initial=0, *, minvalue=0, maxvalue=2**63 - 1, dark=None):
        super().__init__(parent, title, dark=dark)
        self.minvalue = minvalue
        self.maxvalue = maxvalue
        ttk.Label(self.body, text=prompt, wraplength=440, style=self._s_label).pack(anchor='w', pady=(0, 12))
        self.value = tk.StringVar(value=str(initial))
        entry = ttk.Entry(self.body, textvariable=self.value, width=34, style=self._s_entry)
        entry.pack(fill='x')
        entry.selection_range(0, 'end')
        self.finish(entry)

    def submit(self):
        raw = self.value.get().strip()
        try:
            num = int(raw)
        except ValueError:
            messagebox.showwarning('检查输入', '请输入有效的整数。', parent=self)
            return
        if not self.minvalue <= num <= self.maxvalue:
            messagebox.showwarning('检查输入', f'数值必须在 {self.minvalue} 到 {self.maxvalue} 之间。', parent=self)
            return
        self.result = num
        self.destroy()


class NotesDialog(Form):
    def __init__(self, parent, video_name, initial='', *, dark=None):
        super().__init__(parent, '视频备注', dark=dark)
        ttk.Label(self.body, text=video_name, style=self._s_heading, wraplength=520).pack(anchor='w')
        ttk.Label(self.body, text='记录内容摘要、时间点或学习心得。备注独立保存，不会变成标签。',
                  wraplength=520, style=self._s_muted).pack(anchor='w', pady=(8, 14))
        frame = ttk.Frame(self.body, style=self._s_frame)
        frame.pack(fill='both', expand=True)
        text_opts = {'width': 60, 'height': 13, 'wrap': 'word', 'undo': True, 'padx': 12, 'pady': 12}
        if self.dark:
            text_opts.update(
                bg=_DARK_SURFACE, fg=_DARK_TEXT, insertbackground=_DARK_TEXT,
                selectbackground=_DARK_SELECT_BG, selectforeground='#FFFFFF',
                relief='flat', highlightthickness=1, highlightbackground=_DARK_BORDER,
                font=('Microsoft YaHei UI', 10),
            )
        self.text = tk.Text(frame, **text_opts)
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.text.yview, style=self._s_scroll)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.text.pack(fill='both', expand=True)
        self.text.insert('1.0', initial)
        self.text.edit_reset()
        ttk.Label(self.body, text='回车换行 · Ctrl + S 保存 · 清空后确定可删除备注',
                  style=self._s_muted).pack(anchor='w', pady=(8, 0))
        self.bind('<Control-s>', self.save_shortcut)
        self.finish(self.text, submit_on_return=False)

    def save_shortcut(self, _):
        self.submit()
        return 'break'

    def submit(self):
        self.result = self.text.get('1.0', 'end-1c')
        self.destroy()


class ChoiceDialog(Form):
    def __init__(self, parent, title, prompt, choices):
        super().__init__(parent, title)
        self.choices = choices
        ttk.Label(self.body, text=prompt, wraplength=440).pack(anchor='w', pady=(0, 14))
        self.combo = ttk.Combobox(self.body, values=[name for _, name in choices], state='readonly', width=48)
        self.combo.pack(fill='x')
        if choices:
            self.combo.current(0)
        self.finish(self.combo)

    def submit(self):
        index = self.combo.current()
        if index >= 0:
            self.result = self.choices[index][0]
            self.destroy()


class TagDialog(Form):
    def __init__(self, parent, available, initial=(), batch=False, *, dark=None):
        super().__init__(parent, '追加标签' if batch else '选择标签', dark=dark)
        self.options = {}
        for tag in [*available, *initial]:
            self.options.setdefault(tag.casefold(), tag)
        self.selected = {tag.casefold() for tag in initial}
        self.visible = []
        ttk.Label(self.body, text='选择已有标签，也可以手动添加', style=self._s_heading).pack(anchor='w')
        ttk.Label(self.body, text='可多选；批量操作会保留原有标签。' if batch else '点击标签选中或取消；取消全部勾选可清空标签。', style=self._s_muted).pack(anchor='w', pady=(6, 14))
        self.filter_var = tk.StringVar()
        search = ttk.Entry(self.body, textvariable=self.filter_var, width=52, style=self._s_entry)
        search.pack(fill='x')
        ttk.Label(self.body, text='输入关键词筛选已有标签', style=self._s_muted).pack(anchor='w', pady=(3, 8))
        frame = ttk.Frame(self.body, style=self._s_frame)
        frame.pack(fill='both', expand=True)
        lb_bg = _DARK_SURFACE if self.dark else 'white'
        lb_fg = _DARK_TEXT if self.dark else '#20343E'
        lb_sel_bg = _DARK_SELECT_BG if self.dark else '#DCEFE9'
        lb_sel_fg = '#FFFFFF' if self.dark else '#125D53'
        self.listbox = tk.Listbox(
            frame, selectmode='multiple', exportselection=False, height=10,
            background=lb_bg, foreground=lb_fg, selectbackground=lb_sel_bg,
            selectforeground=lb_sel_fg, relief='flat', activestyle='none',
            highlightthickness=1 if self.dark else 0,
            highlightbackground=_DARK_BORDER if self.dark else lb_bg,
        )
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.listbox.yview, style=self._s_scroll)
        scroll.pack(side='right', fill='y')
        self.listbox.pack(side='left', fill='both', expand=True)
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.bind('<<ListboxSelect>>', lambda _: self.remember_selection())
        self.summary_var = tk.StringVar()
        ttk.Label(self.body, textvariable=self.summary_var, style=self._s_muted).pack(anchor='w', pady=(8, 14))
        ttk.Label(self.body, text='手动添加新标签（逗号分隔）', style=self._s_label).pack(anchor='w')
        manual = ttk.Frame(self.body, style=self._s_frame)
        manual.pack(fill='x', pady=(6, 0))
        self.new_var = tk.StringVar()
        ttk.Entry(manual, textvariable=self.new_var, width=38, style=self._s_entry).pack(side='left', fill='x', expand=True)
        ttk.Button(manual, text='＋ 加入', style=self._s_btn, command=self.add_new).pack(side='right', padx=(8, 0))
        self.filter_var.trace_add('write', self.filter_choices)
        self.filter_choices()
        self.finish(search)

    def remember_selection(self):
        self.selected.difference_update(self.visible)
        self.selected.update(self.visible[index] for index in self.listbox.curselection())
        self.summary_var.set(f'已选择 {len(self.selected)} 个标签  ·  共 {len(self.options)} 个可用标签')

    def filter_choices(self, *_):
        self.remember_selection()
        query = self.filter_var.get().strip().casefold()
        self.visible = sorted((key for key in self.options if query in key), key=lambda key: self.options[key].casefold())
        self.listbox.delete(0, 'end')
        for index, key in enumerate(self.visible):
            self.listbox.insert('end', self.options[key])
            if key in self.selected:
                self.listbox.selection_set(index)

    def add_new(self):
        import re
        from .store import clean_tags
        try:
            additions = clean_tags(re.split(r'[,，;；\n]+', self.new_var.get()))
        except ValueError as exc:
            messagebox.showwarning('检查标签', str(exc), parent=self)
            return False
        self.remember_selection()
        for tag in additions:
            self.options.setdefault(tag.casefold(), tag)
            self.selected.add(tag.casefold())
        self.visible = []
        self.listbox.selection_clear(0, 'end')
        self.filter_var.set('')
        self.new_var.set('')
        self.summary_var.set(f'已选择 {len(self.selected)} 个标签  ·  共 {len(self.options)} 个可用标签')
        return True

    def submit(self):
        if not self.add_new():
            return
        self.result = [self.options[key] for key in sorted(self.selected)]
        self.destroy()


class MilkDialog(Form):
    def __init__(self, parent, video_name, *, position=0.0, counts=None, initial_note='',
                 title='🥛 记录一杯牛奶', confirm_text='确认记录 🥛', time_label=None,
                 allow_backfill=True, dark=None):
        from .formatting import clock_text
        from .store import MAX_MILK_NOTE_LEN
        self.max_len = MAX_MILK_NOTE_LEN
        self.recorded_at = None
        super().__init__(parent, title, dark=dark)
        ttk.Label(self.body, text=video_name, style=self._s_heading, wraplength=480).pack(anchor='w')
        self._initial_time = (time_label or datetime.now().strftime('%Y-%m-%d %H:%M')).replace('T', ' ')[:16]
        ttk.Label(
            self.body,
            text=f'视频位置：{clock_text(position)}' + (
                f'  ·  本视频本年 {counts["year"]} 杯 / 累计 {counts["total"]} 杯' if counts is not None else ''
            ),
            style=self._s_muted,
        ).pack(anchor='w', pady=(8, 12))

        self.allow_backfill = bool(allow_backfill)
        self.time_var = tk.StringVar(value=self._initial_time)
        if self.allow_backfill:
            ttk.Label(self.body, text='记录时间（可修改补记历史日期，格式 YYYY-MM-DD HH:MM）', style=self._s_label).pack(anchor='w')
            trow = ttk.Frame(self.body, style=self._s_frame)
            trow.pack(fill='x', pady=(6, 12))
            ttk.Entry(trow, textvariable=self.time_var, width=26, style=self._s_entry).pack(side='left', fill='x', expand=True)
            ttk.Button(
                trow, text='昨天', width=5, style=self._s_btn,
                command=lambda: self.time_var.set((datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d %H:%M')),
            ).pack(side='right', padx=(6, 0))
            ttk.Button(
                trow, text='现在', width=5, style=self._s_btn,
                command=lambda: self.time_var.set(datetime.now().strftime('%Y-%m-%d %H:%M')),
            ).pack(side='right', padx=(6, 0))

        ttk.Label(self.body, text='备注（可选，直接回车即可确认）', style=self._s_label).pack(anchor='w')
        self.note_var = tk.StringVar(value=initial_note)
        entry = ttk.Entry(self.body, textvariable=self.note_var, width=52, style=self._s_entry)
        entry.pack(fill='x', pady=(6, 0))
        entry.selection_range(0, 'end')
        self.finish(entry, confirm_text=confirm_text)

    def submit(self):
        note = self.note_var.get().strip()
        if len(note) > self.max_len:
            messagebox.showwarning('检查输入', f'备注最多 {self.max_len} 个字符。', parent=self)
            return
        if self.allow_backfill:
            raw_t = self.time_var.get().strip().replace('T', ' ')
            if raw_t and raw_t != self._initial_time:
                parsed = None
                for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'):
                    try:
                        parsed = datetime.strptime(raw_t, fmt)
                        break
                    except ValueError:
                        continue
                if parsed is None:
                    messagebox.showwarning('检查时间格式', '时间格式应为 YYYY-MM-DD HH:MM（例如 2026-12-07 22:30）。', parent=self)
                    return
                self.recorded_at = parsed.strftime('%Y-%m-%dT%H:%M:%S')
        self.result = note
        self.destroy()
