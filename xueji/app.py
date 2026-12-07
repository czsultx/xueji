"""Chinese native desktop interface for an offline catalog."""
import json
import subprocess
import sys
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path, PurePosixPath

from .actions import Actions, split_tags, guarded
from .store import STATES
from .thumbnail_ui import ThumbnailUI
from .gallery import Gallery
from .duplicate_ui import DuplicateWindow, review_removal
from .duplicates import Candidate
from .favorites import favorite_nodes

BG = '#F5F7FB'
INK = '#25324A'
MUTED = '#8B95A8'
TEAL = '#6578D9'


def size_text(size):
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if size < 1024 or unit == 'TB':
            return f'{size:.0f} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= 1024


def media_summary(row):
    seconds=int(row.get('duration') or 0)
    duration=(f'{seconds//3600}:{seconds//60%60:02}:{seconds%60:02}' if seconds>=3600
              else f'{seconds//60}:{seconds%60:02}') if row.get('duration') else '时长未知'
    resolution=f'{row["width"]}×{row["height"]}' if row.get('width') and row.get('height') else '分辨率未知'
    return f'{duration}  ·  {size_text(row["size"])}  ·  {resolution}'


class Application(Actions, ThumbnailUI):
    media_summary = staticmethod(media_summary)

    def __init__(self, root, store):
        self.root, self.store = root, store
        self.scope = {}
        self.current_nav = 'all'
        self.folder_positions = {}
        self.nav_map = {}
        self.edit_id = None
        self.editor_snapshot = None
        self.scan_active = False
        self.cancel_scan = lambda: None
        self.search_job = None
        self.rows = {}
        self.player = None
        self.folder_rows = {}
        self.sort_column = None
        self.sort_reverse = False
        self.prefs = self.load_prefs()
        self.init_images()
        self.setup_style()
        root.title('学迹 · 本地学习资料库')
        root.configure(background=BG)
        width = min(1460, root.winfo_screenwidth()-80)
        height = min(920, root.winfo_screenheight()-90)
        saved_geom = self.prefs.get('window_geometry')
        root.geometry(saved_geom if isinstance(saved_geom, str) and 'x' in saved_geom else f'{width}x{height}')
        root.minsize(1100, 690)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.build_menu()
        self.build_header()
        self.build_body()
        if self.prefs.get('gallery_mode') is False:
            self.toggle_view()
        if self.prefs.get('details_visible') is True:
            self.toggle_details()
        self.status_var = tk.StringVar(value='本机存档已就绪 · 硬盘离线时也可浏览和整理')
        footer = ttk.Frame(root, padding=(22, 10))
        footer.pack(side='bottom', fill='x', before=self.body)
        ttk.Label(footer, textvariable=self.status_var, style='Muted.TLabel').pack(side='left')
        root.bind('<Control-f>', self.focus_search)
        root.bind('<Control-s>', lambda _: self.save_details())
        root.bind('<F5>', lambda _: self.scan_source())
        self.refresh_all()

    def _prefs_path(self):
        return self.store.path.parent / 'ui-prefs.json'

    def load_prefs(self):
        try:
            with self._prefs_path().open('r', encoding='utf-8') as stream:
                data = json.load(stream)
                return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_prefs(self):
        path = self._prefs_path()
        try:
            if self.store.is_source_location(path):
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.prefs, ensure_ascii=False, indent=2), encoding='utf-8')
        except OSError:
            pass

    def open_mobile_link(self):
        roots = []
        if getattr(sys, 'frozen', False):
            exe_dir = Path(sys.executable).parent
            roots.extend([exe_dir, exe_dir / 'mobile', exe_dir.parent / 'mobile'])
        else:
            roots.append(Path(__file__).resolve().parents[1] / 'mobile')
        for folder in roots:
            for name in ('XueJi-Android-Link.exe', 'XueJi-Android-Link-1.3.exe', 'XueJi-Android-Link-1.2.exe'):
                candidate = folder / name
                if candidate.is_file():
                    subprocess.Popen([str(candidate)], cwd=str(folder))
                    self.notice('已打开手机连接窗口（局域网共享）。')
                    return
        script = Path(__file__).resolve().parents[1] / 'mobile' / 'share.py'
        if not getattr(sys, 'frozen', False) and script.is_file():
            subprocess.Popen([sys.executable, str(script)], cwd=str(script.parent))
            self.notice('已启动手机连接服务（局域网共享）。')
            return
        messagebox.showinfo('未找到手机连接组件', '请将 XueJi-Android-Link.exe 放在程序同目录或 mobile 目录中再试。', parent=self.root)

    def setup_style(self):
        # Match the pixel-based layout to a consistent baseline at Windows DPI.
        # The detail pane scrolls when the window has less vertical space.
        self.root.tk.call('tk', 'scaling', 4 / 3)
        self.root.option_add('*Font', ('Microsoft YaHei UI', 10))
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', font=('Microsoft YaHei UI', 10), background=BG, foreground=INK)
        style.configure('TFrame', background=BG)
        style.configure('Card.TFrame', background='white')
        style.configure('TLabel', background=BG, foreground=INK)
        style.configure('Muted.TLabel', foreground=MUTED)
        style.configure('Heading.TLabel', font=('Microsoft YaHei UI', 13, 'bold'))
        style.configure('Card.TLabel', background='white')
        style.configure('CardMuted.TLabel', background='white', foreground=MUTED, font=('Microsoft YaHei UI', 9))
        style.configure('TButton', background='white', bordercolor='#DDE5E9', borderwidth=0, relief='flat', padding=(12, 9), focuscolor=TEAL)
        style.map('TButton', background=[('active', '#EBEEFD')], foreground=[('disabled', '#A8B5BA')])
        style.configure('Primary.TButton', background=TEAL, foreground='white', bordercolor=TEAL)
        style.map('Primary.TButton', background=[('active', '#5367C4'), ('disabled', '#B5C9C4')], foreground=[('disabled', '#F1F6F4')])
        style.configure('TEntry', padding=8, fieldbackground='white', bordercolor='#DAE3E8')
        style.configure('TCombobox', padding=7, fieldbackground='white', bordercolor='#DAE3E8')
        style.map('TCombobox', fieldbackground=[('readonly', 'white')], selectbackground=[('readonly', 'white')], selectforeground=[('readonly', INK)])
        style.configure('Treeview', rowheight=44, background='white', fieldbackground='white', borderwidth=0, font=('Microsoft YaHei UI', 10))
        style.map('Treeview', background=[('selected', '#EBEEFD')], foreground=[('selected', '#5367C4')])
        style.configure('Treeview.Heading', background='#EDF2F4', foreground=MUTED, padding=(8, 10), font=('Microsoft YaHei UI', 9))
        style.map('Treeview.Heading', background=[('active', '#E3EBEF')])
        style.configure('Video.Treeview', rowheight=64)
        style.configure('Nav.Treeview', rowheight=42, background='#F5F7FB', fieldbackground='#F5F7FB', font=('Microsoft YaHei UI', 10))
        style.map('Nav.Treeview', background=[('selected', '#E7EBFB')], foreground=[('selected', '#5367C4')])
        style.layout('Nav.Treeview', [('Treeview.treearea', {'sticky': 'nswe'})])
        style.configure('Vertical.TScrollbar', background='#DCE1ED', troughcolor=BG, borderwidth=0, arrowsize=10)
        style.layout('Vertical.TScrollbar', [('Vertical.Scrollbar.trough', {'sticky':'ns', 'children':[
            ('Vertical.Scrollbar.thumb', {'expand':'1', 'sticky':'nswe'})]})])
        style.configure('TCheckbutton', background=BG)
        style.configure('Horizontal.TProgressbar', background=TEAL)
        self.style = style

    def build_menu(self):
        menu = tk.Menu(self.root)
        sources = tk.Menu(menu, tearoff=False)
        sources.add_command(label='添加资料源…', command=self.add_source)
        sources.add_command(label='编辑资料源 / 修改根目录…', command=self.edit_source)
        sources.add_command(label='手动更新目录', accelerator='F5', command=self.scan_source)
        sources.add_separator()
        sources.add_command(label='移除资料源存档…', command=self.remove_source)
        menu.add_cascade(label='资料源', menu=sources)
        topics = tk.Menu(menu, tearoff=False)
        topics.add_command(label='新建专题…', command=self.new_collection)
        topics.add_command(label='重命名专题…', command=self.rename_collection)
        topics.add_command(label='删除专题…', command=self.delete_collection)
        menu.add_cascade(label='专题', menu=topics)
        backups = tk.Menu(menu, tearoff=False)
        backups.add_command(label='导出备份…', command=self.export_backup)
        backups.add_command(label='恢复备份…', command=self.restore_backup)
        menu.add_cascade(label='备份', menu=backups)
        menu.add_separator()
        menu.add_command(label='手机连接（局域网共享）…', command=self.open_mobile_link)
        menu.add_command(label='使用说明', command=self.about)
        self.app_menu = menu

    def build_header(self):
        header = ttk.Frame(self.root, padding=(28, 16, 28, 12))
        header.pack(fill='x')
        ttk.Label(header, text='学迹', font=('Microsoft YaHei UI', 24, 'bold')).pack(side='left')
        ttk.Label(header, text='  /  让学习有迹可循', style='Muted.TLabel').pack(side='left', padx=12)
        settings = ttk.Menubutton(header, text='设置  ···', style='TButton', menu=self.app_menu)
        settings.pack(side='right', padx=(12, 0))
        ttk.Button(header, text='＋ 添加资料源', style='Primary.TButton', command=self.add_source).pack(side='right')
        self.stat_vars = {key: tk.StringVar(value='0') for key in ('total','sources','learning','collections')}
        summary = ttk.Frame(self.root, padding=(30, 0, 28, 14))
        summary.pack(fill='x')
        ttk.Label(summary, text='我的学习空间', style='Muted.TLabel').pack(side='left')
        for key, label in [('total',' 个视频'), ('sources',' 个资料源')]:
            ttk.Label(summary, textvariable=self.stat_vars[key], foreground=TEAL).pack(side='left', padx=(18,0))
            ttk.Label(summary, text=label, style='Muted.TLabel').pack(side='left')
        ttk.Label(summary, text='● 本机存档 · 离线可用', style='Muted.TLabel').pack(side='right')

    def build_body(self):
        body = ttk.Panedwindow(self.root, orient='horizontal')
        self.body = body
        body.pack(fill='both', expand=True, padx=24)
        left = ttk.Frame(body, width=215)
        center = ttk.Frame(body, padding=(16, 0))
        right = ttk.Frame(body, width=310, padding=(12, 0, 0, 0))
        body.add(left, weight=0)
        body.add(center, weight=1)
        self.detail_panel = right
        self.details_visible = False
        self.build_nav(left)
        self.build_list(center)
        detail_footer = ttk.Frame(right, padding=(0, 0, 20, 0))
        detail_footer.pack(side='bottom', fill='x')
        canvas = tk.Canvas(right, width=310, background=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(right, orient='vertical', command=canvas.yview)
        scroll.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        canvas.configure(yscrollcommand=scroll.set)
        detail = ttk.Frame(canvas, padding=(0, 0, 8, 10))
        window = canvas.create_window((0, 0), window=detail, anchor='nw')
        detail.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(window, width=event.width))

        def wheel(event):
            if (detail.winfo_exists() and event.widget.winfo_toplevel() == self.root
                    and str(event.widget).startswith(str(detail)) and not isinstance(event.widget, tk.Text)
                    and detail.winfo_height() > canvas.winfo_height()):
                canvas.yview_scroll(-int(event.delta / 120), 'units')
                return 'break'

        canvas.bind_all('<MouseWheel>', wheel, add='+')
        self.build_details(detail, detail_footer)

    def build_nav(self, parent):
        title = ttk.Frame(parent)
        title.pack(fill='x', pady=(0, 12))
        ttk.Label(title, text='我的资料库', style='Heading.TLabel').pack(side='left')
        ttk.Button(title, text='＋ 专题', command=self.new_collection, width=7).pack(side='right')
        frame = ttk.Frame(parent)
        frame.pack(fill='both', expand=True)
        self.nav = ttk.Treeview(frame, show='tree', selectmode='browse', style='Nav.Treeview')
        self.nav.column('#0', width=205, minwidth=150)
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.nav.yview)
        self.nav_covers = {}
        self.nav_images = {}
        self.nav_image_job = None
        def scrolled(first,last):
            scroll.set(first,last)
            self.schedule_nav_images()
        self.nav.configure(yscrollcommand=scrolled)
        self.nav.bind('<Destroy>',self.cancel_nav_images)
        self.nav.bind('<<TreeviewOpen>>',lambda _:self.schedule_nav_images())
        self.nav.bind('<Configure>',lambda _:self.schedule_nav_images())
        scroll.pack(side='right', fill='y')
        self.nav.pack(side='left', fill='both', expand=True)
        self.nav.bind('<<TreeviewSelect>>', self.on_nav)
        self.nav_menu = tk.Menu(self.nav, tearoff=False)
        self.nav.bind('<Button-3>', self.nav_folder_menu)
        ttk.Label(parent, text='目录来自本机存档\n硬盘未连接，也能安心整理', style='Muted.TLabel', padding=(4, 12)).pack(side='bottom', anchor='w', before=frame)

    def build_list(self, parent):
        top = ttk.Frame(parent)
        top.pack(fill='x')
        self.title_var = tk.StringVar(value='全部视频')
        ttk.Label(top, textvariable=self.title_var, font=('Microsoft YaHei UI', 20, 'bold')).pack(side='left')
        ttk.Button(top, text='详情', command=self.toggle_details, width=5).pack(side='right')
        self.view_button = ttk.Button(top, text='列表视图', command=self.toggle_view, width=8)
        self.view_button.pack(side='right', padx=8)
        ttk.Button(top, text='视频查重', command=lambda: DuplicateWindow(self), width=8).pack(side='right', padx=4)
        source_menu = ttk.Menubutton(top, text='资料管理 ▾', style='TButton')
        source_menu.pack(side='right')
        commands = tk.Menu(source_menu, tearoff=False)
        commands.add_command(label='手动更新目录', command=self.scan_source)
        commands.add_command(label='补充视频图片', command=self.generate_thumbnails)
        commands.add_command(label='修改根目录', command=self.edit_source)
        source_menu.configure(menu=commands)
        self.subtitle_var = tk.StringVar(value='只读取存档，不会自动扫描硬盘')

        location = ttk.Frame(parent)
        location.pack(fill='x', pady=(10, 10))
        self.up_button = ttk.Button(location, text='↑ 上一级', command=self.go_parent, width=9)
        self.up_button.pack(side='left')
        self.location_var = tk.StringVar(value='全部视频')
        ttk.Label(location, textvariable=self.location_var, style='Muted.TLabel', wraplength=470).pack(side='left', padx=(10, 0))
        search_row = ttk.Frame(parent)
        search_row.pack(fill='x')
        ttk.Label(search_row, text='搜索资料', style='Muted.TLabel').pack(side='left', padx=(0, 12))
        self.search_var = tk.StringVar()
        self.search = ttk.Entry(search_row, textvariable=self.search_var)
        self.search.pack(side='left', fill='x', expand=True)
        self.search.bind('<Escape>', lambda _: (self.search_var.set(''), 'break')[1])
        self.search_var.trace_add('write', self.schedule_search)
        ttk.Button(search_row, text='清空', command=lambda: self.search_var.set(''), width=4).pack(side='left', padx=(5, 8))
        self.filter_state = tk.StringVar(value='全部状态')
        combo = ttk.Combobox(search_row, textvariable=self.filter_state, values=['全部状态', *STATES], state='readonly', width=8)
        combo.pack(side='right')
        combo.bind('<<ComboboxSelected>>', lambda _: self.refresh_videos())
        ttk.Frame(parent, height=12).pack(fill='x')
        tools = ttk.Frame(parent)
        tools.pack(fill='x', pady=(0, 10))
        self.selection_buttons = []
        for text, command in [('打标签', self.batch_tags), ('学习状态', self.batch_state), ('加入专题', self.add_to_collection)]:
            button = ttk.Button(tools, text=text, command=command, width=7)
            button.pack(side='left', padx=(0, 6))
            self.selection_buttons.append(button)
        self.notes_button = ttk.Button(tools, text='备注', command=self.edit_notes, width=4)
        self.notes_button.pack(side='left', padx=(0, 6))
        more = ttk.Menubutton(tools, text='更多 ▾', style='TButton')
        more.pack(side='right')
        menu = tk.Menu(more, tearoff=False)
        menu.add_command(label='♥ 标记为喜欢', command=lambda: self.batch_favorite(True))
        menu.add_command(label='♡ 取消喜欢', command=lambda: self.batch_favorite(False))
        menu.add_separator()
        menu.add_command(label='置顶所选文件夹', command=lambda: self.pin_folders(True))
        menu.add_command(label='取消文件夹置顶', command=lambda: self.pin_folders(False))
        menu.add_separator()
        menu.add_command(label='在专题中上移', command=lambda: self.move_topic_video(-1))
        menu.add_command(label='在专题中下移', command=lambda: self.move_topic_video(1))
        menu.add_command(label='从当前专题移除', command=self.remove_from_collection)
        menu.add_separator()
        menu.add_command(label='重新生成所选视频图片', command=lambda: self.generate_thumbnails(video_ids=self.selected_ids(), force=True))
        menu.add_command(label='使用系统默认播放器', command=lambda: self.open_video(external=True))
        menu.add_command(label='移除所选视频存档…', command=self.remove_videos)
        more.configure(menu=menu)
        area = ttk.Frame(parent, style='Card.TFrame')
        area.pack(fill='both', expand=True)
        columns = ('name', 'tags', 'state', 'source')
        self.video_tree = ttk.Treeview(area, columns=columns, show='tree headings', selectmode='extended', style='Video.Treeview')
        self.video_tree.heading('#0', text='画面')
        self.video_tree.column('#0', width=100, minwidth=100, stretch=False)
        self.video_tree.bind('<Configure>', self.schedule_images)
        for key, label, width in [('name', '名称 / 文件夹', 280), ('tags', '标签 / 类型', 135), ('state', '学习状态', 85), ('source', '资料源', 110)]:
            self.video_tree.heading(key, text=label, command=lambda c=key: self.sort_by(c))
            self.video_tree.column(key, width=width, minwidth=70, stretch=key in ('name', 'tags'))
        vs = ttk.Scrollbar(area, orient='vertical', command=self.video_tree.yview)
        hs = ttk.Scrollbar(area, orient='horizontal', command=self.video_tree.xview)
        self.video_tree.configure(yscrollcommand=lambda *args: (vs.set(*args), self.schedule_images()), xscrollcommand=hs.set)
        area.rowconfigure(0, weight=1)
        area.columnconfigure(0, weight=1)
        self.list_scrollbars = (vs, hs)
        self.gallery = Gallery(area, self)
        self.gallery.grid(row=0, column=0, columnspan=2, sticky='nsew')
        self.gallery_mode = True
        self.video_tree.bind('<Button-3>', lambda e: self.folder_menu(self.video_tree.identify_row(e.y), e))
        self.video_tree.tag_configure('odd', background='#F8FAFB')
        self.video_tree.tag_configure('missing', foreground='#AE7644')
        self.video_tree.tag_configure('folder', foreground=TEAL, font=('Microsoft YaHei UI', 10, 'bold'))
        self.video_tree.bind('<<TreeviewSelect>>', self.on_video_selection)
        self.video_tree.bind('<Double-1>', self.double_click)
        self.video_tree.bind('<Return>', lambda _: self.activate_selection())
        self.video_tree.bind('<BackSpace>', lambda _: self.go_parent())
        self.video_tree.bind('<Control-c>', lambda _: self.gallery.shortcut_copy())
        self.video_tree.bind('<Control-x>', lambda _: self.gallery.shortcut_cut())
        self.video_tree.bind('<Control-v>', lambda _: self.gallery.shortcut_paste())
        self.video_tree.bind('<Delete>', lambda _: self.gallery.shortcut_delete())
        self.empty = tk.Frame(area, background='white', padx=12, pady=14)
        self.empty_title = tk.Label(self.empty, text='让学习资料，有迹可循', font=('Microsoft YaHei UI', 16, 'bold'), background='white', foreground=INK)
        self.empty_title.pack(pady=(0, 10))
        self.empty_hint = tk.Label(self.empty, text='添加一块硬盘或一个文件夹\n扫描一次，断开硬盘后仍能浏览和整理', font=('Microsoft YaHei UI', 10), justify='center', background='white', foreground=MUTED)
        self.empty_hint.pack(pady=(0, 16))
        self.empty_button = ttk.Button(self.empty, text='＋ 添加第一个资料源', style='Primary.TButton', command=self.add_source)
        self.empty_button.pack()
        for widget in (self.empty,self.empty_title,self.empty_hint):
            widget.bind('<Button-3>',lambda e:self.folder_menu(None,e))
        self.list_count = tk.StringVar(value='0 个视频')
        ttk.Label(parent, textvariable=self.list_count, style='Muted.TLabel').pack(side='bottom', anchor='w', pady=(10, 0), before=area)

    def toggle_details(self):
        if self.details_visible:
            self.body.forget(self.detail_panel)
        else:
            self.body.add(self.detail_panel, weight=0)
        self.details_visible = not self.details_visible
        self.gallery.schedule()

    def toggle_view(self):
        vs, hs = self.list_scrollbars
        self.gallery_mode = not self.gallery_mode
        if self.gallery_mode:
            self.video_tree.grid_remove()
            vs.grid_remove()
            hs.grid_remove()
            self.gallery.grid()
            self.view_button.configure(text='列表视图')
            self.gallery.schedule()
        else:
            self.gallery.grid_remove()
            self.video_tree.grid(row=0, column=0, sticky='nsew')
            vs.grid(row=0, column=1, sticky='ns')
            hs.grid(row=1, column=0, sticky='ew')
            self.view_button.configure(text='卡片视图')
            self.schedule_images()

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
        self.favorite_button = ttk.Button(card, text='♡ 喜欢', command=self.toggle_favorite)
        self.favorite_button.pack(anchor='w', pady=(12, 0))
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
        self.notes = tk.Text(notes_frame, height=5, width=28, wrap='word', undo=True, background='white', foreground=INK, relief='flat', padx=10, pady=10, highlightthickness=1, highlightbackground='#DAE3E8', highlightcolor=TEAL)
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

    def notice(self, text):
        self.status_var.set(text)

    def refresh_stats(self):
        counts = self.store.counts()
        counts['sources'] = len(self.store.sources())
        counts['collections'] = len(self.store.collections())
        for key, variable in self.stat_vars.items():
            variable.set(f'{counts[key]:,}')

    def cancel_nav_images(self,event):
        if event.widget == self.nav and self.nav_image_job is not None:
            self.root.after_cancel(self.nav_image_job)
            self.nav_image_job = None

    def schedule_nav_images(self):
        if self.nav_image_job is None:
            self.nav_image_job = self.root.after_idle(self.paint_nav_images)

    def paint_nav_images(self):
        self.nav_image_job = None
        visible = {self.nav.identify_row(y) for y in range(0,self.nav.winfo_height(),12)}
        for item in self.nav_images.keys()-visible:
            if self.nav.exists(item):
                self.nav.item(item,image='')
            del self.nav_images[item]
        for item in visible-self.nav_images.keys():
            scope,_ = self.nav_map.get(item,({},''))
            vid = self.nav_covers.get((scope.get('source_id'),scope.get('folder','').casefold()))
            if vid:
                preview = self.cached_variant(vid, 5)
                if preview:
                    self.nav_images[item] = preview
                    self.nav.item(item,image=preview)

    def refresh_nav(self):
        self.nav_covers = self.store.navigation_covers()
        self.nav_images.clear()
        self.schedule_nav_images()
        self.folder_meta = self.store.folder_metadata()
        opened = {item for item in self.nav_map if self.nav.exists(item) and self.nav.item(item, 'open')}
        for group in ('sources', 'collections', 'tags'):
            if self.nav.exists(group) and self.nav.item(group, 'open'):
                opened.add(group)
        children = self.nav.get_children()
        if children:
            self.nav.delete(*children)
        self.nav_map = {'all': ({}, '全部视频'), 'favorites': ({'favorite': True}, '我喜欢的')}
        self.nav.insert('', 'end', iid='all', text='  全部视频')
        self.nav.insert('', 'end', iid='favorites', text=f'  ♥ 我喜欢的  ·  {self.store.counts()["favorites"] + sum(bool(m.get("favorite")) for m in self.folder_meta.values())}')
        self.favorite_nodes = favorite_nodes(self.store.videos(favorite=True))
        self.nav.item('favorites', open='favorites' in opened or self.current_nav.startswith('fav'))
        for key, node in self.favorite_nodes.items():
            self.nav.insert(node['parent'], 'end', iid=key, text=f'{node["name"]}  ·  {node["video_count"]}', open=key in opened)
            self.nav_map[key] = (node['scope'], node['name'])
        self.nav.insert('', 'end', iid='sources', text='资料源', open=True)
        for source in self.store.sources():
            sid = source['id']
            item = f'source:{sid}'
            self.nav.insert('sources', 'end', iid=item, text=f'{source["name"]}  ·  {source["count"]}', open=item in opened)
            self.nav_map[item] = ({'source_id': sid}, source['name'])
            parents=set()
            for folder in self.store.folders(sid):
                key = f'folder:{sid}:{folder}'
                parent_path = str(PurePosixPath(folder).parent)
                parent_key = item if parent_path == '.' else f'folder:{sid}:{parent_path}'
                parents.add(parent_key)
                liked = self.folder_meta.get((sid,folder.casefold()), {}).get('favorite')
                label = (f'♥{liked} ' if liked else '') + PurePosixPath(folder).name
                self.nav.insert(parent_key, 'end', iid=key, text=label, open=key in opened)
                self.nav_map[key] = ({'source_id': sid, 'folder': folder}, PurePosixPath(folder).name)
            def priority(key):
                path=self.nav_map[key][0]['folder']
                meta=self.folder_meta.get((sid,path.casefold()),{})
                return not meta.get('pinned'),-meta.get('favorite',0)
            for parent in parents:
                children=sorted(self.nav.get_children(parent),key=priority)
                self.nav.set_children(parent,*children)
        self.nav.insert('', 'end', iid='collections', text='课程 / 专题', open=True)
        for topic in self.store.collections():
            item = f'collection:{topic["id"]}'
            self.nav.insert('collections', 'end', iid=item, text=f'{topic["name"]}  ·  {topic["count"]}')
            self.nav_map[item] = ({'collection_id': topic['id']}, topic['name'])
        self.nav.insert('', 'end', iid='tags', text='标签', open=True)
        sid = self.scope.get('source_id')
        self.refresh_tag_nav(sid if f'source:{sid}' in self.nav_map else None)
        if self.current_nav not in self.nav_map:
            source_key = f'source:{self.scope.get("source_id")}'
            self.current_nav = 'favorites' if self.scope.get('favorite') else (source_key if source_key in self.nav_map else 'all')
            self.scope = self.nav_map[self.current_nav][0]
            self.refresh_tag_nav(self.scope.get('source_id'))
        self.nav.selection_set(self.current_nav)
        self.nav.focus(self.current_nav)
        self.title_var.set(self.nav_map[self.current_nav][1])

    def refresh_tag_nav(self,sid):
        for child in self.nav.get_children('tags'):
            self.nav_map.pop(child,None)
            self.nav.delete(child)
        name = self.nav_map[f'source:{sid}'][1] if sid is not None else '全部视频'
        self.nav.item('tags',text=f'标签 · {name}')
        for tag,count in self.store.tags(sid):
            key = 'tag:' + tag
            self.nav.insert('tags','end',iid=key,text=f'# {tag}  ·  {count}')
            scope = {'tag':tag}
            if sid is not None:
                scope['source_id'] = sid
            self.nav_map[key] = (scope,f'# {tag}')

    def refresh_all(self):
        self.flush_editor()
        if self.player and self.player.winfo_exists():
            self.player.sync_like()
        self.clear_image_caches()
        self.refresh_nav()
        self.refresh_stats()
        self.refresh_videos()

    def refresh_videos(self):
        self.flush_editor()
        selection = self.video_tree.selection()
        sid = self.scope.get('source_id')
        hierarchical = sid is not None and 'tag' not in self.scope and not self.search_var.get().strip() and self.filter_state.get() not in STATES
        rows = self.store.videos(query=self.search_var.get(), state=self.filter_state.get(), recursive=not hierarchical, **self.scope)
        folders = self.store.child_folders(sid, self.scope.get('folder', '')) if hierarchical else []
        self.folder_rows = {f'folder:{sid}:{folder["relative_path"]}': folder for folder in folders}
        if self.scope.get('favorite'):
            matches = self.store.videos(query=self.search_var.get(), state=self.filter_state.get(), **self.scope)
            matched_nodes = favorite_nodes(matches)
            # Use canonical paths from the complete favorite tree, even with a filter.
            matched = {key.casefold(): node for key, node in matched_nodes.items()}
            self.folder_rows = {key: dict(node, video_count=matched[key.casefold()]['video_count'],
                                          cover_ids=matched[key.casefold()].get('cover_ids', []))
                                for key, node in self.favorite_nodes.items()
                                if node['parent'] == self.current_nav and key.casefold() in matched}
            folder_path = self.scope.get('folder', '').casefold()
            rows = [v for v in matches if sid is not None and
                    v['relative_path'].rpartition('/')[0].casefold() == folder_path]
            folders = list(self.folder_rows.values())
            hierarchical = True
        tag = self.scope.get('tag')
        if (self.current_nav == 'favorites' or tag) and self.filter_state.get() not in STATES:
            parents = {}
            query = self.search_var.get().strip().casefold()
            for key, (scope, name) in self.nav_map.items():
                if not key.startswith('folder:'):
                    continue
                source, path = scope['source_id'], scope['folder']
                if sid is not None and source != sid:
                    continue
                meta = self.folder_meta.get((source, path.casefold()), {})
                matches = (tag.casefold() in [t.casefold() for t in meta.get('tags', [])]
                           if tag else meta.get('favorite'))
                if not matches or query not in path.casefold():
                    continue
                parent = path.rpartition('/')[0]
                if (source, parent) not in parents:
                    parents[source, parent] = {f['relative_path'].casefold(): f
                        for f in self.store.child_folders(source, parent)}
                folder = parents[source, parent].get(path.casefold())
                if folder:
                    self.folder_rows[key] = dict(folder, source_id=source, source_name=self.store.source(source)['name'])
        for folder in self.folder_rows.values():
            source = folder.get('source_id', folder.get('scope', {}).get('source_id', sid))
            folder['source_id'] = source
            folder.update(self.folder_meta.get((source, folder['relative_path'].casefold()), {}))
        source_view = sid is not None and not self.scope.get('favorite') and 'collection_id' not in self.scope
        self.folder_rows = dict(sorted(self.folder_rows.items(), key=lambda pair: (
            not pair[1].get('pinned'), -pair[1].get('favorite',0))))
        folders = list(self.folder_rows.values())
        if self.sort_column and 'collection_id' not in self.scope:
            key = {'source': 'source_name'}.get(self.sort_column, self.sort_column)
            rows.sort(key=lambda row: str(row[key]).casefold(), reverse=self.sort_reverse)
        if 'collection_id' not in self.scope:
            # Stable grouping keeps the selected sort order within each group.
            rows.sort(key=lambda row: -row['favorite'])
        self.rows = {str(row['id']): row for row in rows}
        self.edit_id = None
        children = self.video_tree.get_children()
        if children:
            self.video_tree.delete(*children)
        for item, folder in self.folder_rows.items():
            kind = folder.get('kind', '文件夹')
            source_name = folder.get('source_name') or (self.store.source(sid)['name'] if sid is not None else '')
            self.video_tree.insert('', 'end', iid=item, values=(('↑ ' if folder.get('pinned') else '') + (f'♥{folder["favorite"]} ' if folder.get('favorite') else '') + f'▸  {folder["name"]}', ' · '.join(folder.get('tags', [])) or f'{kind} · {folder["video_count"]} 个视频' , (f'进入 {folder.get("opens",0)} 次' if folder['relative_path'] else '—'), source_name), tags=('folder',))
        for index, row in enumerate(rows):
            self.video_tree.insert('', 'end', iid=str(row['id']), image=self.placeholder, values=self.row_values(row), tags=(('odd',) if index % 2 else ()) + (('missing',) if row['missing'] else ()))
        if source_view and self.folder_rows:
            # Keep manual pins first, then favorites of either type, then ordinary entries.
            def priority(item):
                folder = self.folder_rows.get(item)
                if folder and folder.get('pinned'):
                    return (0,-folder.get('favorite',0))
                record = folder or self.rows[item]
                return (1,-record.get('favorite',0))

            order = sorted(self.video_tree.get_children(), key=priority)
            self.video_tree.set_children('', *order)
        selected = [item for item in selection if item in self.rows or item in self.folder_rows]
        self.video_tree.selection_set(selected)
        if selected:
            self.video_tree.see(selected[0])
        self.display_selection()
        if self.gallery_mode:
            if selected:
                self.gallery.pending_item = selected[0]
            else:
                self.gallery.canvas.yview_moveto(0)
        self.gallery.schedule()
        self.schedule_images()
        self.list_count.set((f'{len(folders)} 个文件夹 · {len(rows):,} 个视频（当前层）' if hierarchical or folders else f'{len(rows):,} 个视频  ·  Ctrl / Shift 多选') + ('  ·  专题内按学习顺序排列' if 'collection_id' in self.scope else ''))
        self.up_button.configure(state='normal' if sid is not None and (self.scope.get('folder') or self.scope.get('favorite')) else 'disabled')
        if sid is not None:
            source = self.store.source(sid)
            last = source['last_scan'].replace('T', ' ') if source['last_scan'] else '尚未扫描'
            self.subtitle_var.set(f'上次存档：{last}  ·  ' + ('双击文件夹进入' if hierarchical else '筛选当前目录及全部子目录'))
            self.location_var.set(source['name'] + (' / ' + self.scope['folder'].replace('/', ' / ') if self.scope.get('folder') else ' / 根目录'))
        else:
            self.subtitle_var.set('目录来自本机存档 · 播放时才检查文件是否可用')
            self.location_var.set(self.title_var.get())
        if tag and sid is not None:
            self.location_var.set(f'{source["name"]} / 标签 / {tag}')
        if self.scope.get('favorite'):
            self.location_var.set('我喜欢的' + (' / ' + self.store.source(sid)['name'] if sid is not None else '') +
                                  (' / ' + self.scope['folder'].replace('/', ' / ') if self.scope.get('folder') else ''))
            self.list_count.set(f'{len(folders)} 个' + ('资料盘或文件夹' if sid is None else '文件夹') + f' · {len(rows)} 个喜欢的视频（当前层）')
        if not rows and not folders:
            no_sources = not self.store.sources()
            self.empty_title.configure(text='让学习资料，有迹可循' if no_sources else '这里还没有视频')
            self.empty_hint.configure(text='添加一块硬盘或一个文件夹\n扫描一次，断开硬盘后仍能浏览和整理' if no_sources else '在视频详情中点击“♡ 喜欢”\n喜欢的视频会集中显示在这里' if self.scope.get('favorite') else '试试清空搜索或切换分类\n接入硬盘后，可手动更新目录')
            if no_sources:
                self.empty_button.pack()
            else:
                self.empty_button.pack_forget()
            if hierarchical:
                self.empty_title.configure(text='此文件夹暂无已收录内容')
                self.empty_hint.configure(text='当前层没有子文件夹或视频\n可返回上一级，或接入硬盘后手动更新')
            if self.scope.get('favorite'):
                self.empty_title.configure(text='这里还没有喜欢的内容')
                self.empty_hint.configure(text='点击视频卡片上的心形即可收藏\n有筛选条件时，也可以试试清空搜索或切换状态')
            self.empty.place(relx=.5, rely=.48, anchor='center')
        else:
            self.empty.place_forget()

    @staticmethod
    def row_values(row):
        return ((f'♥{row["favorite"]} ' if row['favorite'] else '') + ('△ ' if row['missing'] else '') + row['name'], ' · '.join(row['tags']) or '—', row['state'], f"{row['source_name']} · 打开 {row.get('opens',0)} 次")

    def record_video_open(self, video_id):
        self.store.record_video_open(video_id)
        item=str(video_id)
        if item in self.rows:
            row=self.rows[item]
            row['opens']=row.get('opens',0)+1
            self.video_tree.item(item,values=self.row_values(row))
            self.gallery.schedule()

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
            self.favorite_button.configure(text=f'♥ 喜欢 {video["favorite"]} 次' if video['favorite'] else '♡ 喜欢')
            self.detail_name.set(video['name'])
            self.detail_info.set(f'{video["source_name"]}  ·  {media_summary(video)}\n' + ('上次扫描未找到 · 存档已保留' if video['missing'] else '已收录 · 播放时检查可用性'))
            self.path_var.set(video['relative_path'])
            self.tags_var.set('，'.join(video['tags']))
            self.state_var.set(video['state'])
            self.notes.insert('1.0', video['notes'])
            self.editor_snapshot = (self.tags_var.get(), video['notes'], video['state'])
        else:
            self.favorite_button.configure(text='♡ 喜欢')
            self.detail_name.set(f'已选择 {len(ids)} 个视频' if ids else '选择一个视频')
            self.detail_info.set('可使用列表上方按钮批量打标签、设置状态或加入专题。' if ids else '在列表中选择视频，查看标签和笔记。')
            self.path_var.set('')
            self.tags_var.set('')
            self.state_var.set('未学')
            self.editor_snapshot = None
        self.notes.edit_reset()
        self.notes.configure(state='normal' if one else 'disabled')
        for widget in (self.tags_entry, self.tag_picker_button, self.favorite_button, self.play_button, self.folder_button, self.save_button, self.relink_button):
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

    def on_nav(self, _=None):
        items = self.nav.selection()
        if not items or items[0] == self.current_nav or items[0] not in self.nav_map:
            return
        try:
            self.flush_editor()
        except Exception as exc:
            messagebox.showerror('修改未保存', str(exc), parent=self.root)
            self.nav.selection_set(self.current_nav)
            return
        destination = items[0]
        previous = self.current_nav
        if destination in self.folder_rows:
            view = self.gallery.canvas if self.gallery_mode else self.video_tree
            self.folder_positions[previous] = (destination, self.gallery_mode, view.yview()[0])
        saved = self.folder_positions.get(destination)
        previous_sid = self.scope.get('source_id')
        self.current_nav = items[0]
        self.scope, title = self.nav_map[items[0]]
        if self.scope.get('source_id') != previous_sid:
            self.refresh_tag_nav(self.scope.get('source_id'))
        if self.scope.get('folder'):
            sid,path = self.scope['source_id'],self.scope['folder']
            self.store.record_folder_open(sid,path)
            meta = self.folder_meta.setdefault((sid,path.casefold()), {})
            meta['opens'] = meta.get('opens',0)+1
        self.title_var.set(title)
        self.refresh_videos()
        if saved and saved[0] == previous and self.video_tree.exists(previous):
            self.video_tree.selection_set(previous)
            self.video_tree.focus(previous)
            self.display_selection()
            if self.gallery_mode:
                self.gallery.pending_fraction = saved[2] if saved[1] else None
                self.gallery.pending_item = previous
                self.gallery.schedule()
            else:
                if saved[1]:
                    self.video_tree.see(previous)
                else:
                    self.root.after_idle(lambda: self.video_tree.yview_moveto(saved[2])
                                         if self.current_nav == destination else None)

    def navigate(self, item):
        if self.nav.exists(item):
            self.nav.selection_set(item)
            self.nav.see(item)
            self.on_nav()

    def schedule_search(self, *_):
        if self.search_job:
            self.root.after_cancel(self.search_job)
        self.search_job = self.root.after(240, self.run_search)

    def run_search(self):
        if self.search_job:
            self.root.after_cancel(self.search_job)
        self.search_job = None
        self.refresh_videos()

    def focus_search(self, _=None):
        self.search.focus_set()
        self.search.selection_range(0, 'end')
        return 'break'

    def sort_by(self, column):
        if 'collection_id' in self.scope:
            self.notice('专题按学习顺序排列。选择一个视频，在“更多”中上移或下移。')
            return
        self.sort_reverse = not self.sort_reverse if self.sort_column == column else False
        self.sort_column = column
        self.refresh_videos()

    def double_click(self, event):
        if self.video_tree.identify_region(event.x, event.y) in ('cell', 'tree'):
            item = self.video_tree.identify_row(event.y)
            if item:
                self.video_tree.selection_set(item)
                self.activate_selection()

    def add_like_count_menu(self,menu,*,vid=None,folder=None,player=None):
        from tkinter.simpledialog import askinteger
        def set_count(value=None):
            video_id=player.current['id'] if player and vid is None else vid
            if value is None:
                current=(self.store.is_favorite(video_id) if folder is None else
                         self.folder_meta.get((folder[0],folder[1].casefold()),{}).get('favorite',0))
                owner = player if (player and player.winfo_exists()) else self.root
                value=askinteger('自定义喜欢次数','喜欢次数（0 表示不喜欢）',parent=owner,
                                 initialvalue=current,minvalue=0,maxvalue=2**63-1)
                if value is None:
                    return
            self.flush_editor()
            if player and (player.before_like is None or getattr(player,'before_like_video',None)!=video_id):
                player.remember_before_like(video_id)
                player.before_like_video=video_id
            self.store.set_like_count(value,vid=video_id,folder=folder)
            self.refresh_all()
        menu.add_command(label='喜欢设为 1 次',command=lambda:set_count(1))
        menu.add_command(label='自定义喜欢次数…',command=set_count)

    def nav_folder_menu(self, event):
        item = self.nav.identify_row(event.y)
        scope, _ = self.nav_map.get(item, ({}, ''))
        folder = scope.get('folder')
        if not folder:
            return
        sid = scope['source_id']
        liked = self.folder_meta.get((sid,folder.casefold()), {}).get('favorite', False)

        def apply(add):
            self.flush_editor()
            if add:
                self.store.add_like(folders=[(sid,folder)])
            else:
                self.store.mark_folders([(sid,folder)],'favorite',False)
            self.refresh_all()

        self.nav_menu.delete(0, 'end')
        self.nav_menu.add_command(label='喜欢 +1', command=lambda:apply(True))
        self.add_like_count_menu(self.nav_menu,folder=(sid,folder))
        if liked:
            self.nav_menu.add_command(label='不喜欢（清零）',command=lambda:apply(False))
        try:
            self.nav_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.nav_menu.grab_release()
        return 'break'

    @guarded
    def copy_files(self,cut):
        from .file_ops import copy_paths
        paths=[]
        for key in self.video_tree.selection():
            row=self.folder_rows.get(key) or self.rows.get(key)
            if row and row['relative_path']:
                paths.append(Path(self.store.source(row['source_id'])['root'])/row['relative_path'])
        copy_paths(paths,cut)
        self.notice(f'已{"剪切" if cut else "复制"} {len(paths)} 项，可在目标文件夹粘贴。')

    @guarded
    def paste_into(self,sid,path):
        from .file_ops import paste_files
        self.flush_editor()
        def release_player(moving_paths):
            if self.player and self.player.winfo_exists() and self.player.current:
                playing = (Path(self.player.current['root']) / self.player.current['relative_path']).resolve()
                if any(playing == p or playing.is_relative_to(p) for p in moving_paths):
                    self.close_player()
        try:
            count=paste_files(self.store,sid,path,self.root.winfo_id(),on_before_move=release_player)
        finally:
            self.refresh_all()
        self.notice(f'粘贴完成：{count} 项。')

    def review_video_removal(self):
        rows=[]
        for vid in self.selected_ids():
            video=self.store.video(vid)
            rows.append(Candidate(Path(video['root'])/video['relative_path'],video['size'],
                                  video.get('width'),video.get('height'),0,vid,video['modified']))
        review_removal(self,self.root,rows)

    def folder_menu(self, item, event):
        folder = self.folder_rows.get(item)
        row = self.rows.get(item)
        if item and item not in self.video_tree.selection():
            self.video_tree.selection_set(item)
            self.on_video_selection()
        menu = tk.Menu(self.root, tearoff=False)
        single = len(self.video_tree.selection())==1
        if item and single:
            menu.add_command(label='打开文件夹' if folder else '播放视频', command=self.activate_selection)
            if row:
                menu.add_command(label='打开所在文件夹',command=lambda:self.open_video(folder=True))
        if row or (folder and folder['relative_path']):
            menu.add_command(label='剪切',command=lambda:self.copy_files(True))
            menu.add_command(label='复制',command=lambda:self.copy_files(False))
        target=folder or self.scope
        sid=target.get('source_id')
        if sid is not None:
            path=target.get('relative_path',target.get('folder',''))
        elif row:
            sid=row['source_id']
            path=row['relative_path'].rpartition('/')[0]
        if sid is not None:
            menu.add_command(label='粘贴到此文件夹' if folder else '粘贴到当前目录',
                             command=lambda:self.paste_into(sid,path))
        if item and single and (row or (folder and folder['relative_path'])):
            menu.add_separator()
            record=folder or row
            menu.add_command(label='喜欢 +1',command=self.toggle_favorite)
            if folder:
                self.add_like_count_menu(menu,folder=(folder['source_id'],folder['relative_path']))
            else:
                self.add_like_count_menu(menu,vid=int(item))
            if record.get('favorite'):
                menu.add_command(label='不喜欢（清零）',command=lambda:self.batch_favorite(False))
            menu.add_command(label='编辑标签',command=self.choose_tags)
        if single and folder and folder['relative_path']:
            menu.add_command(label='取消置顶' if folder.get('pinned') else '置顶文件夹',
                             command=lambda:self.pin_folders(not folder.get('pinned')))
        if row and all(key in self.rows for key in self.video_tree.selection()):
            menu.add_separator()
            menu.add_command(label='删除所选视频…',command=self.review_video_removal)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            if menu.winfo_ismapped():
                menu.bind('<Unmap>', lambda _: menu.after_idle(menu.destroy))
            else:
                menu.after_idle(menu.destroy)

    def activate_selection(self):
        selected = self.video_tree.selection()
        if len(selected) != 1:
            return
        if selected[0] in self.folder_rows:
            self.navigate(selected[0])
        else:
            self.open_video()

    def go_parent(self):
        sid, folder = self.scope.get('source_id'), self.scope.get('folder')
        if self.scope.get('favorite'):
            if self.current_nav in self.favorite_nodes:
                self.navigate(self.favorite_nodes[self.current_nav]['parent'])
            return
        if sid is None or not folder:
            return
        parent = str(PurePosixPath(folder).parent)
        self.navigate(f'source:{sid}' if parent == '.' else f'folder:{sid}:{parent}')

    def close(self):
        try:
            self.flush_editor()
        except Exception as exc:
            messagebox.showerror('修改未保存', f'{exc}\n请保存修改后再退出。', parent=self.root)
            return
        try:
            if self.root.state() == 'normal':
                self.prefs['window_geometry'] = self.root.geometry()
            self.prefs['gallery_mode'] = self.gallery_mode
            self.prefs['details_visible'] = self.details_visible
            self.save_prefs()
        except tk.TclError:
            pass
        if self.scan_active:
            self.cancel_scan()
        self.close_player()
        self.store.close()
        self.root.destroy()
