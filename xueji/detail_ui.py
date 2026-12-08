"""Right-hand detail inspector and dirty-tracked metadata editor."""
import tkinter as tk
from tkinter import ttk, messagebox

from .actions import split_tags
from .formatting import media_summary
from .store import STATES

INK = '#25324A'
TEAL = '#6578D9'


class DetailUI:
    def build_details(self, parent, footer):
        ttk.Label(parent, text='视频详情', style='Heading.TLabel').pack(anchor='w', pady=(5, 14))
        card = ttk.Frame(parent, style='Card.TFrame', padding=16)
        card.pack(fill='x')
        self.detail_image = ttk.Label(card, style='CardMuted.TLabel', anchor='center')
        self.detail_image.pack(fill='x', pady=(0, 8))
        self.detail_name = tk.StringVar(value='选择一个视频')
        ttk.Label(card, text='VIDEO  /  本机存档', style='CardMuted.TLabel').pack(anchor='w')
        ttk.Label(card, textvariable=self.detail_name, style='Card.TLabel', font=('Microsoft YaHei UI', 12, 'bold'), wraplength=256).pack(anchor='w', pady=(12, 8))
        self.detail_info = tk.StringVar(value='在列表中选择视频，查看标签和笔记。')
        ttk.Label(card, textvariable=self.detail_info, style='CardMuted.TLabel', wraplength=256).pack(anchor='w')
        action_bar = ttk.Frame(card, style='Card.TFrame')
        action_bar.pack(fill='x', pady=(12, 0))
        self.favorite_button = ttk.Button(action_bar, text='♡ 喜欢', command=self.toggle_favorite)
        self.favorite_button.pack(side='left')
        self.milk_detail_button = ttk.Button(action_bar, text='🥛 牛奶', command=self.record_milk_for_selected)
        self.milk_detail_button.pack(side='left', padx=(8, 0))
        self.path_var = tk.StringVar()
        self.path_entry = ttk.Entry(parent, textvariable=self.path_var, state='readonly', width=30)
        self.path_entry.pack(fill='x', pady=(10, 5))
        ttk.Label(parent, text='相对路径 · 可选中复制', style='Muted.TLabel', font=('Microsoft YaHei UI', 9)).pack(anchor='w')
        launch = ttk.Frame(parent)
        launch.pack(fill='x', pady=(12, 14))
        self.play_button = ttk.Button(launch, text='▶ 播放', style='Primary.TButton', command=self.open_video)
        self.play_button.pack(side='left', fill='x', expand=True)
        self.folder_button = ttk.Button(launch, text='所在文件夹', command=lambda: self.open_video(folder=True))
        self.folder_button.pack(side='right', padx=(8, 0))
        tag_header = ttk.Frame(parent)
        tag_header.pack(fill='x')
        ttk.Label(tag_header, text='标签', font=('Microsoft YaHei UI', 10, 'bold')).pack(side='left')
        self.tag_picker_button = ttk.Button(tag_header, text='选择 / 新增', command=self.choose_tags)
        self.tag_picker_button.pack(side='right')
        self.tags_var = tk.StringVar()
        self.tags_entry = ttk.Entry(parent, textvariable=self.tags_var)
        self.tags_entry.pack(fill='x', pady=(5, 3))
        ttk.Label(parent, text='使用逗号分隔，如：Python，入门', style='Muted.TLabel', font=('Microsoft YaHei UI', 9)).pack(anchor='w')
        state_row = ttk.Frame(parent)
        state_row.pack(fill='x', pady=(14, 12))
        ttk.Label(state_row, text='学习状态', font=('Microsoft YaHei UI', 10, 'bold')).pack(side='left')
        self.state_var = tk.StringVar(value='未学')
        self.state_combo = ttk.Combobox(state_row, textvariable=self.state_var, values=STATES, state='readonly', width=10)
        self.state_combo.pack(side='right')
        ttk.Label(parent, text='备注', font=('Microsoft YaHei UI', 10, 'bold')).pack(anchor='w', pady=(0, 6))
        ttk.Label(parent, text='独立于标签 · 支持多行文字', style='Muted.TLabel').pack(anchor='w', pady=(0, 6))
        notes_frame = ttk.Frame(parent)
        notes_frame.pack(fill='both', expand=True)
        self.notes = tk.Text(
            notes_frame, height=5, width=28, wrap='word', undo=True, background='white',
            foreground=INK, relief='flat', padx=10, pady=10, highlightthickness=1,
            highlightbackground='#DAE3E8', highlightcolor=TEAL,
        )
        scroll = ttk.Scrollbar(notes_frame, orient='vertical', command=self.notes.yview)
        self.notes.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.notes.pack(side='left', fill='both', expand=True)
        self.save_button = ttk.Button(footer, text='保存修改   Ctrl + S', style='Primary.TButton', command=self.save_details)
        self.save_button.pack(fill='x', pady=(12, 4))
        bottom = ttk.Frame(footer)
        bottom.pack(fill='x')
        ttk.Label(bottom, text='切换视频时自动保存', style='Muted.TLabel', font=('Microsoft YaHei UI', 9)).pack(side='left')
        self.relink_button = ttk.Button(bottom, text='重新定位', command=self.relink_video)
        self.relink_button.pack(side='right')

    def flush_editor(self):
        if self.edit_id is None:
            return
        values = (self.tags_var.get(), self.notes.get('1.0', 'end-1c'), self.state_var.get())
        if values != self.editor_snapshot:
            self.store.edit_video(self.edit_id, split_tags(values[0]), values[1], values[2])
            self.editor_snapshot = values
            row = self.store.video(self.edit_id)
            if self.video_tree.exists(str(self.edit_id)):
                self.video_tree.item(str(self.edit_id), values=self.row_values(row))
            self.refresh_stats()

    def display_selection(self):
        self.gallery.schedule()
        ids = self.selected_ids()
        one = len(ids) == 1
        self.show_detail_image(ids[0] if one else None)
        self.edit_id = ids[0] if one else None
        self.notes.configure(state='normal')
        self.notes.delete('1.0', 'end')
        if one:
            video = self.store.video(ids[0])
            milk = self.store.video_milk_counts(ids[0])
            self.favorite_button.configure(text=f'♥ 喜欢 {video["favorite"]} 次' if video['favorite'] else '♡ 喜欢')
            if milk['total'] == 0:
                milk_label = '🥛 牛奶'
            elif milk['year'] == milk['total']:
                milk_label = f'🥛 {milk["year"]} 杯'
            else:
                milk_label = f'🥛 本年{milk["year"]}/总{milk["total"]}'
            self.milk_detail_button.configure(text=milk_label)
            self.detail_name.set(video['name'])
            self.detail_info.set(
                f'{video["source_name"]}  ·  {media_summary(video)}\n'
                + ('上次扫描未找到 · 存档已保留' if video['missing'] else '已收录 · 播放时检查可用性')
            )
            self.path_var.set(video['relative_path'])
            self.tags_var.set('，'.join(video['tags']))
            self.state_var.set(video['state'])
            self.notes.insert('1.0', video['notes'])
            self.editor_snapshot = (self.tags_var.get(), video['notes'], video['state'])
        else:
            self.favorite_button.configure(text='♡ 喜欢')
            self.milk_detail_button.configure(text='🥛 牛奶')
            self.detail_name.set(f'已选择 {len(ids)} 个视频' if ids else '选择一个视频')
            self.detail_info.set('可使用列表上方按钮批量打标签、设置状态或加入专题。' if ids else '在列表中选择视频，查看标签和笔记。')
            self.path_var.set('')
            self.tags_var.set('')
            self.state_var.set('未学')
            self.editor_snapshot = None
        self.notes.edit_reset()
        self.notes.configure(state='normal' if one else 'disabled')
        for widget in (self.tags_entry, self.tag_picker_button, self.favorite_button, self.milk_detail_button,
                       self.play_button, self.folder_button, self.save_button, self.relink_button):
            widget.configure(state='normal' if one else 'disabled')
        self.state_combo.configure(state='readonly' if one else 'disabled')
        for button in self.selection_buttons:
            button.configure(state='normal' if ids else 'disabled')
        if self.selected_folders():
            self.selection_buttons[0].configure(state='normal')
        self.notes_button.configure(state='normal' if one else 'disabled')
        selected = self.video_tree.selection()
        if not ids and len(selected) == 1 and selected[0] in self.folder_rows:
            folder = self.folder_rows[selected[0]]
            self.detail_name.set(folder['name'])
            self.detail_info.set(f'{folder.get("kind", "文件夹")} · {folder["video_count"]} 个视频（含子目录）\n双击或按回车进入，离线也能浏览。')
            self.path_var.set(folder['relative_path'])
            if folder['relative_path']:
                self.favorite_button.configure(state='normal', text=f'♥ 喜欢 {folder["favorite"]} 次' if folder.get('favorite') else '♡ 喜欢')
                self.tag_picker_button.configure(state='normal')
                self.tags_var.set('，'.join(folder.get('tags', [])))

    def on_video_selection(self, _=None):
        ids = self.selected_ids()
        if len(ids) == 1 and ids[0] == self.edit_id:
            return
        try:
            self.flush_editor()
        except Exception as exc:
            messagebox.showerror('修改未保存', str(exc), parent=self.root)
            if self.edit_id is not None:
                self.video_tree.selection_set(str(self.edit_id))
            return
        self.display_selection()
