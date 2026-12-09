"""Chinese native desktop interface for an offline catalog."""
import json
import subprocess
import sys
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

from .actions import Actions, split_tags, guarded
from .detail_ui import DetailUI
from .duplicate_ui import DuplicateWindow, review_removal
from .duplicates import Candidate
from .favorites import favorite_nodes
from .formatting import media_summary, size_text
from .gallery import Gallery
from .milk_ui import MilkView
from .nav_ui import NavUI
from .store import STATES
from .thumbnail_ui import ThumbnailUI

BG = '#F5F7FB'
INK = '#25324A'
MUTED = '#8B95A8'
TEAL = '#6578D9'


class Application(Actions, ThumbnailUI, NavUI, DetailUI):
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
        width = min(1460, root.winfo_screenwidth() - 80)
        height = min(920, root.winfo_screenheight() - 90)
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
        from .prefs import load_prefs
        return load_prefs(self.store.path)

    def save_prefs(self):
        from .prefs import save_prefs
        save_prefs(self.store, self.prefs)

    def _get_subtitle_service(self):
        if getattr(self, '_subtitle_service', None) is None:
            from .subtitles import SubtitleService

            def _deliver(ev):
                try:
                    self.root.after(0, lambda p=ev: self.player.on_subtitle_event(p) if self.player and self.player.winfo_exists() else None)
                except tk.TclError:
                    pass

            self._subtitle_service = SubtitleService(self.store.path, on_live_event=_deliver)
        return self._subtitle_service

    def subtitle_start(self, video_id, position, mode, source_lang):
        try:
            self._get_subtitle_service().start_live(
                video_id, position=position, display_mode=mode, source_lang=source_lang, owner='classic'
            )
        except Exception as exc:
            if self.player and self.player.winfo_exists():
                self.player.on_subtitle_event({'video_id': video_id, 'status': 'error', 'message': str(exc)})

    def subtitle_seek(self, video_id, position):
        if getattr(self, '_subtitle_service', None) is not None:
            self._subtitle_service.seek_live(video_id, position)

    def subtitle_heartbeat(self, video_id, position):
        if getattr(self, '_subtitle_service', None) is not None:
            self._subtitle_service.heartbeat_live(video_id, position)

    def subtitle_stop(self):
        if getattr(self, '_subtitle_service', None) is not None:
            self._subtitle_service.stop_live()

    def open_mobile_link(self):
        roots = []
        if getattr(sys, 'frozen', False):
            exe_dir = Path(sys.executable).parent
            roots.extend([exe_dir, exe_dir / 'mobile', exe_dir.parent / 'mobile'])
        else:
            roots.append(Path(__file__).resolve().parents[1] / 'mobile')
        for folder in roots:
            candidates = [folder / 'XueJi-Android-Link.exe']
            if folder.is_dir():
                candidates.extend(sorted(folder.glob('XueJi-Android-Link-*.exe'), reverse=True))
            for candidate in candidates:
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
        style.layout('Vertical.TScrollbar', [('Vertical.Scrollbar.trough', {'sticky': 'ns', 'children': [
            ('Vertical.Scrollbar.thumb', {'expand': '1', 'sticky': 'nswe'})]})])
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
        self.stat_vars = {key: tk.StringVar(value='0') for key in ('total', 'sources', 'learning', 'collections')}
        summary = ttk.Frame(self.root, padding=(30, 0, 28, 14))
        summary.pack(fill='x')
        ttk.Label(summary, text='我的学习空间', style='Muted.TLabel').pack(side='left')
        for key, label in [('total', ' 个视频'), ('sources', ' 个资料源')]:
            ttk.Label(summary, textvariable=self.stat_vars[key], foreground=TEAL).pack(side='left', padx=(18, 0))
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
        self.catalog_view = ttk.Frame(center)
        self.catalog_view.pack(fill='both', expand=True)
        self.milk_view = MilkView(center, self)
        self.build_nav(left)
        self.build_list(self.catalog_view)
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
            if (isinstance(event.widget, tk.Misc) and detail.winfo_exists()
                    and event.widget.winfo_toplevel() == self.root
                    and str(event.widget).startswith(str(detail)) and not isinstance(event.widget, tk.Text)
                    and detail.winfo_height() > canvas.winfo_height()):
                canvas.yview_scroll(-int(event.delta / 120), 'units')
                return 'break'

        canvas.bind_all('<MouseWheel>', wheel, add='+')
        self.build_details(detail, detail_footer)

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
        for widget in (self.empty, self.empty_title, self.empty_hint):
            widget.bind('<Button-3>', lambda e: self.folder_menu(None, e))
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

    def notice(self, text):
        self.status_var.set(text)

    def refresh_stats(self, *, counts=None, sources=None, collections=None):
        data = dict(counts if counts is not None else self.store.counts())
        data['sources'] = len(sources if sources is not None else self.store.sources())
        data['collections'] = len(collections if collections is not None else self.store.collections())
        for key, variable in self.stat_vars.items():
            variable.set(f'{data[key]:,}')

    def show_center_view(self, *, milk=False):
        if milk:
            if self.catalog_view.winfo_manager():
                self.catalog_view.pack_forget()
            if not self.milk_view.winfo_manager():
                self.milk_view.pack(fill='both', expand=True)
            self.milk_view.refresh()
            self.milk_view.start_polling()
        else:
            self.milk_view.stop_polling()
            if self.milk_view.winfo_manager():
                self.milk_view.pack_forget()
            if not self.catalog_view.winfo_manager():
                self.catalog_view.pack(fill='both', expand=True)

    def refresh_milk_views(self):
        counts = self.store.counts()
        self.refresh_nav_milk_badge(counts=counts)
        if self.current_nav == 'milk':
            self.milk_view.refresh()
        elif self.edit_id is not None:
            self.display_selection()
        if self.player and self.player.winfo_exists() and self.player.current:
            self.player.show_milk(self.player.current['id'])

    def refresh_all(self, *, clear_images=False):
        self.flush_editor()
        if self.player and self.player.winfo_exists():
            self.player.sync_like()
        if clear_images:
            self.clear_image_caches()
        counts = self.store.counts()
        sources = self.store.sources()
        collections = self.store.collections()
        self.refresh_nav(counts=counts, sources=sources, collections=collections)
        self.refresh_stats(counts=counts, sources=sources, collections=collections)
        if self.current_nav == 'milk':
            self.show_center_view(milk=True)
        else:
            self.show_center_view(milk=False)
            self.refresh_videos()

    def refresh_videos(self):
        self.flush_editor()
        selection = self.video_tree.selection()
        sid = self.scope.get('source_id')
        source_names = self.store.source_names()
        hierarchical = sid is not None and 'tag' not in self.scope and not self.search_var.get().strip() and self.filter_state.get() not in STATES
        if self.scope.get('favorite'):
            matches = self.store.videos(query=self.search_var.get(), state=self.filter_state.get(), **self.scope)
            matched_nodes = favorite_nodes(matches)
            # Use canonical paths from the complete favorite tree, even with a filter.
            matched = {key.casefold(): node for key, node in matched_nodes.items()}
            self.folder_rows = {
                key: dict(node, video_count=matched[key.casefold()]['video_count'],
                          cover_ids=matched[key.casefold()].get('cover_ids', []))
                for key, node in self.favorite_nodes.items()
                if node['parent'] == self.current_nav and key.casefold() in matched
            }
            folder_path = self.scope.get('folder', '').casefold()
            rows = [v for v in matches if sid is not None and v['relative_path'].rpartition('/')[0].casefold() == folder_path]
            folders = list(self.folder_rows.values())
            hierarchical = True
        else:
            rows = self.store.videos(query=self.search_var.get(), state=self.filter_state.get(), recursive=not hierarchical, **self.scope)
            folders = self.store.child_folders(sid, self.scope.get('folder', '')) if hierarchical else []
            self.folder_rows = {f'folder:{sid}:{folder["relative_path"]}': folder for folder in folders}
        tag = self.scope.get('tag')
        if (self.current_nav == 'favorites' or tag) and self.filter_state.get() not in STATES:
            parents = {}
            query = self.search_var.get().strip().casefold()
            for key, (scope, _) in self.nav_map.items():
                if not key.startswith('folder:'):
                    continue
                source, path = scope['source_id'], scope['folder']
                if sid is not None and source != sid:
                    continue
                meta = self.folder_meta.get((source, path.casefold()), {})
                matches = (tag.casefold() in [t.casefold() for t in meta.get('tags', [])] if tag else meta.get('favorite'))
                if not matches or query not in path.casefold():
                    continue
                parent = path.rpartition('/')[0]
                if (source, parent) not in parents:
                    parents[source, parent] = {
                        f['relative_path'].casefold(): f
                        for f in self.store.child_folders(source, parent)
                    }
                folder = parents[source, parent].get(path.casefold())
                if folder:
                    self.folder_rows[key] = dict(folder, source_id=source, source_name=source_names.get(source, ''))
        for folder in self.folder_rows.values():
            source = folder.get('source_id', folder.get('scope', {}).get('source_id', sid))
            folder['source_id'] = source
            folder.update(self.folder_meta.get((source, folder['relative_path'].casefold()), {}))
        source_view = sid is not None and not self.scope.get('favorite') and 'collection_id' not in self.scope
        self.folder_rows = dict(sorted(self.folder_rows.items(), key=lambda pair: (
            not pair[1].get('pinned'), -pair[1].get('favorite', 0)
        )))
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
        current_source_name = source_names.get(sid, '') if sid is not None else ''
        for item, folder in self.folder_rows.items():
            kind = folder.get('kind', '文件夹')
            source_name = folder.get('source_name') or current_source_name
            self.video_tree.insert(
                '', 'end', iid=item,
                values=(
                    ('↑ ' if folder.get('pinned') else '') + (f'♥{folder["favorite"]} ' if folder.get('favorite') else '') + f'▸  {folder["name"]}',
                    ' · '.join(folder.get('tags', [])) or f'{kind} · {folder["video_count"]} 个视频',
                    (f'进入 {folder.get("opens", 0)} 次' if folder['relative_path'] else '—'),
                    source_name,
                ),
                tags=('folder',),
            )
        for index, row in enumerate(rows):
            self.video_tree.insert(
                '', 'end', iid=str(row['id']), image=self.placeholder, values=self.row_values(row),
                tags=(('odd',) if index % 2 else ()) + (('missing',) if row['missing'] else ()),
            )
        if source_view and self.folder_rows:
            # Keep manual pins first, then favorites of either type, then ordinary entries.
            def priority(item):
                folder = self.folder_rows.get(item)
                if folder and folder.get('pinned'):
                    return (0, -folder.get('favorite', 0))
                record = folder or self.rows[item]
                return (1, -record.get('favorite', 0))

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
        self.list_count.set(
            (f'{len(folders)} 个文件夹 · {len(rows):,} 个视频（当前层）' if hierarchical or folders else f'{len(rows):,} 个视频  ·  Ctrl / Shift 多选')
            + ('  ·  专题内按学习顺序排列' if 'collection_id' in self.scope else '')
        )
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
            self.location_var.set(
                '我喜欢的' + (' / ' + source_names.get(sid, '') if sid is not None else '')
                + (' / ' + self.scope['folder'].replace('/', ' / ') if self.scope.get('folder') else '')
            )
            self.list_count.set(f'{len(folders)} 个' + ('资料盘或文件夹' if sid is None else '文件夹') + f' · {len(rows)} 个喜欢的视频（当前层）')
        if not rows and not folders:
            no_sources = not source_names
            self.empty_title.configure(text='让学习资料，有迹可循' if no_sources else '这里还没有视频')
            self.empty_hint.configure(
                text='添加一块硬盘或一个文件夹\n扫描一次，断开硬盘后仍能浏览和整理' if no_sources
                else '在视频详情中点击“♡ 喜欢”\n喜欢的视频会集中显示在这里' if self.scope.get('favorite')
                else '试试清空搜索或切换分类\n接入硬盘后，可手动更新目录'
            )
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
        return (
            (f'♥{row["favorite"]} ' if row['favorite'] else '') + ('△ ' if row['missing'] else '') + row['name'],
            ' · '.join(row['tags']) or '—',
            row['state'],
            f"{row['source_name']} · 打开 {row.get('opens', 0)} 次",
        )

    def record_video_open(self, video_id):
        self.store.record_video_open(video_id)
        item = str(video_id)
        if item in self.rows:
            row = self.rows[item]
            row['opens'] = row.get('opens', 0) + 1
            self.video_tree.item(item, values=self.row_values(row))
            self.gallery.schedule()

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
        if self.current_nav == 'milk':
            return self.milk_view.focus_search()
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

    def add_like_count_menu(self, menu, *, vid=None, folder=None, player=None):
        from tkinter.simpledialog import askinteger

        def set_count(value=None):
            video_id = player.current['id'] if player and vid is None else vid
            if value is None:
                current = (
                    self.store.is_favorite(video_id) if folder is None
                    else self.folder_meta.get((folder[0], folder[1].casefold()), {}).get('favorite', 0)
                )
                owner = player if (player and player.winfo_exists()) else self.root
                value = askinteger(
                    '自定义喜欢次数', '喜欢次数（0 表示不喜欢）', parent=owner,
                    initialvalue=current, minvalue=0, maxvalue=2**63 - 1,
                )
                if value is None:
                    return
            self.flush_editor()
            if player and (player.before_like is None or getattr(player, 'before_like_video', None) != video_id):
                player.remember_before_like(video_id)
                player.before_like_video = video_id
            self.store.set_like_count(value, vid=video_id, folder=folder)
            self.refresh_all()

        menu.add_command(label='喜欢设为 1 次', command=lambda: set_count(1))
        menu.add_command(label='自定义喜欢次数…', command=set_count)

    @guarded
    def copy_files(self, cut):
        from .file_ops import copy_paths
        paths = []
        for key in self.video_tree.selection():
            row = self.folder_rows.get(key) or self.rows.get(key)
            if row and row['relative_path']:
                paths.append(Path(self.store.source(row['source_id'])['root']) / row['relative_path'])
        copy_paths(paths, cut)
        self.notice(f'已{"剪切" if cut else "复制"} {len(paths)} 项，可在目标文件夹粘贴。')

    @guarded
    def paste_into(self, sid, path):
        from .file_ops import paste_files
        self.flush_editor()

        def release_player(moving_paths):
            if self.player and self.player.winfo_exists() and self.player.current:
                playing = (Path(self.player.current['root']) / self.player.current['relative_path']).resolve()
                if any(playing == p or playing.is_relative_to(p) for p in moving_paths):
                    self.close_player()

        try:
            count = paste_files(self.store, sid, path, self.root.winfo_id(), on_before_move=release_player)
        finally:
            self.refresh_all()
        self.notice(f'粘贴完成：{count} 项。')

    def review_video_removal(self):
        rows = []
        for vid in self.selected_ids():
            video = self.store.video(vid)
            rows.append(Candidate(
                Path(video['root']) / video['relative_path'], video['size'],
                video.get('width'), video.get('height'), 0, vid, video['modified'],
            ))
        review_removal(self, self.root, rows)

    def folder_menu(self, item, event):
        folder = self.folder_rows.get(item)
        row = self.rows.get(item)
        if item and item not in self.video_tree.selection():
            self.video_tree.selection_set(item)
            self.on_video_selection()
        menu = tk.Menu(self.root, tearoff=False)
        single = len(self.video_tree.selection()) == 1
        if item and single:
            menu.add_command(label='打开文件夹' if folder else '播放视频', command=self.activate_selection)
            if row:
                menu.add_command(label='打开所在文件夹', command=lambda: self.open_video(folder=True))
        if row or (folder and folder['relative_path']):
            menu.add_command(label='剪切', command=lambda: self.copy_files(True))
            menu.add_command(label='复制', command=lambda: self.copy_files(False))
        target = folder or self.scope
        sid = target.get('source_id')
        if sid is not None:
            path = target.get('relative_path', target.get('folder', ''))
        elif row:
            sid = row['source_id']
            path = row['relative_path'].rpartition('/')[0]
        if sid is not None:
            menu.add_command(
                label='粘贴到此文件夹' if folder else '粘贴到当前目录',
                command=lambda: self.paste_into(sid, path),
            )
        if item and single and (row or (folder and folder['relative_path'])):
            menu.add_separator()
            record = folder or row
            menu.add_command(label='喜欢 +1', command=self.toggle_favorite)
            if folder:
                self.add_like_count_menu(menu, folder=(folder['source_id'], folder['relative_path']))
            else:
                self.add_like_count_menu(menu, vid=int(item))
                menu.add_command(label='🥛 记录一杯牛奶…', command=lambda: self.record_milk_for_video(int(item)))
            if record.get('favorite'):
                menu.add_command(label='不喜欢（清零）', command=lambda: self.batch_favorite(False))
            menu.add_command(label='编辑标签', command=self.choose_tags)
        if single and folder and folder['relative_path']:
            menu.add_command(
                label='取消置顶' if folder.get('pinned') else '置顶文件夹',
                command=lambda: self.pin_folders(not folder.get('pinned')),
            )
        if row and all(key in self.rows for key in self.video_tree.selection()):
            menu.add_separator()
            menu.add_command(label='删除所选视频…', command=self.review_video_removal)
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
        self.milk_view.stop_polling()
        self.close_player()
        if getattr(self, '_subtitle_service', None) is not None:
            self._subtitle_service.shutdown()
            self._subtitle_service = None
        self.store.close()
        self.root.destroy()
