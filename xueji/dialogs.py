import tkinter as tk
from tkinter import ttk, filedialog, messagebox


class Form(tk.Toplevel):
    """Small keyboard-accessible modal form, built before grabbing focus."""
    def __init__(self, parent, title):
        super().__init__(parent)
        self.withdraw()
        self.title(title)
        self.transient(parent)
        self.resizable(False, False)
        self.result = None
        self.body = ttk.Frame(self, padding=24)
        self.body.pack(fill='both', expand=True)
        self.bind('<Escape>', lambda _: self.destroy())
        self.protocol('WM_DELETE_WINDOW', self.destroy)

    def finish(self, first=None, submit_on_return=True, confirm_text='确定'):
        buttons = ttk.Frame(self.body)
        buttons.pack(fill='x', pady=(22, 0))
        ttk.Button(buttons, text=confirm_text, style='Primary.TButton', command=self.submit).pack(side='right')
        ttk.Button(buttons, text='取消', command=self.destroy).pack(side='right', padx=(0, 10))
        if submit_on_return:
            self.bind('<Return>', lambda _: self.submit())
        self.update_idletasks()
        x = self.master.winfo_rootx() + max(0, (self.master.winfo_width()-self.winfo_reqwidth())//2)
        y = self.master.winfo_rooty() + max(0, (self.master.winfo_height()-self.winfo_reqheight())//2)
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
    def __init__(self, parent, title, prompt, initial=''):
        super().__init__(parent, title)
        ttk.Label(self.body, text=prompt, wraplength=460).pack(anchor='w', pady=(0, 12))
        self.value = tk.StringVar(value=initial)
        entry = ttk.Entry(self.body, textvariable=self.value, width=52)
        entry.pack(fill='x')
        entry.selection_range(0, 'end')
        self.finish(entry)

    def submit(self):
        if not self.value.get().strip():
            messagebox.showwarning('检查输入', '内容不能为空。', parent=self)
            return
        self.result = self.value.get().strip()
        self.destroy()


class NotesDialog(Form):
    def __init__(self, parent, video_name, initial=''):
        super().__init__(parent, '视频备注')
        ttk.Label(self.body, text=video_name, style='Heading.TLabel', wraplength=520).pack(anchor='w')
        ttk.Label(self.body, text='记录内容摘要、时间点或学习心得。备注独立保存，不会变成标签。',
                  wraplength=520, style='Muted.TLabel').pack(anchor='w', pady=(8, 14))
        frame = ttk.Frame(self.body)
        frame.pack(fill='both', expand=True)
        self.text = tk.Text(frame, width=60, height=13, wrap='word', undo=True, padx=12, pady=12)
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.text.pack(fill='both', expand=True)
        self.text.insert('1.0', initial)
        self.text.edit_reset()
        ttk.Label(self.body, text='回车换行 · Ctrl + S 保存 · 清空后确定可删除备注',
                  style='Muted.TLabel').pack(anchor='w', pady=(8, 0))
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
    def __init__(self, parent, available, initial=(), batch=False):
        super().__init__(parent, '追加标签' if batch else '选择标签')
        self.options = {}
        for tag in [*available, *initial]:
            self.options.setdefault(tag.casefold(), tag)
        self.selected = {tag.casefold() for tag in initial}
        self.visible = []
        ttk.Label(self.body, text='选择已有标签，也可以手动添加', style='Heading.TLabel').pack(anchor='w')
        ttk.Label(self.body, text='可多选；批量操作会保留原有标签。' if batch else '点击标签选中或取消；取消全部勾选可清空标签。', style='Muted.TLabel').pack(anchor='w', pady=(6, 14))
        self.filter_var = tk.StringVar()
        search = ttk.Entry(self.body, textvariable=self.filter_var, width=52)
        search.pack(fill='x')
        ttk.Label(self.body, text='输入关键词筛选已有标签', style='Muted.TLabel').pack(anchor='w', pady=(3, 8))
        frame = ttk.Frame(self.body)
        frame.pack(fill='both', expand=True)
        self.listbox = tk.Listbox(frame, selectmode='multiple', exportselection=False, height=10,
                                  background='white', foreground='#20343E', selectbackground='#DCEFE9',
                                  selectforeground='#125D53', relief='flat', activestyle='none')
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.listbox.yview)
        scroll.pack(side='right', fill='y')
        self.listbox.pack(side='left', fill='both', expand=True)
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.bind('<<ListboxSelect>>', lambda _: self.remember_selection())
        self.summary_var = tk.StringVar()
        ttk.Label(self.body, textvariable=self.summary_var, style='Muted.TLabel').pack(anchor='w', pady=(8, 14))
        ttk.Label(self.body, text='手动添加新标签（逗号分隔）').pack(anchor='w')
        manual = ttk.Frame(self.body)
        manual.pack(fill='x', pady=(6, 0))
        self.new_var = tk.StringVar()
        ttk.Entry(manual, textvariable=self.new_var, width=38).pack(side='left', fill='x', expand=True)
        ttk.Button(manual, text='＋ 加入', command=self.add_new).pack(side='right', padx=(8, 0))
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
                 title='🥛 记录一杯牛奶', confirm_text='确认记录 🥛', time_label=None):
        from datetime import datetime
        from .formatting import clock_text
        from .store import MAX_MILK_NOTE_LEN
        self.max_len = MAX_MILK_NOTE_LEN
        super().__init__(parent, title)
        ttk.Label(self.body, text=video_name, style='Heading.TLabel', wraplength=480).pack(anchor='w')
        when = time_label or datetime.now().strftime('%Y-%m-%d %H:%M')
        ttk.Label(
            self.body,
            text=f'记录时间：{when}  ·  视频位置：{clock_text(position)}',
            style='Muted.TLabel',
        ).pack(anchor='w', pady=(8, 2))
        if counts is not None:
            ttk.Label(
                self.body,
                text=f'本视频统计：本年 {counts["year"]} 杯  ·  累计 {counts["total"]} 杯',
                style='Muted.TLabel',
            ).pack(anchor='w', pady=(0, 14))
        else:
            ttk.Frame(self.body, height=12).pack()
        ttk.Label(self.body, text='备注（可选，直接回车即可确认）').pack(anchor='w')
        self.note_var = tk.StringVar(value=initial_note)
        entry = ttk.Entry(self.body, textvariable=self.note_var, width=52)
        entry.pack(fill='x', pady=(6, 0))
        entry.selection_range(0, 'end')
        self.finish(entry, confirm_text=confirm_text)

    def submit(self):
        note = self.note_var.get().strip()
        if len(note) > self.max_len:
            messagebox.showwarning('检查输入', f'备注最多 {self.max_len} 个字符。', parent=self)
            return
        self.result = note
        self.destroy()
