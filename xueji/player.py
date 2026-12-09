"""Dark-cinema learning playback window. Metadata stays local; media stays read-only."""
import ctypes
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .dialogs import MilkDialog, NotesDialog, TagDialog
from .formatting import clock_text
from .loop_ui import LoopBar
from .marker_ui import MarkerPanel
from .mpv_engine import MPV
from .paths import resolve_video
from .prefs import load_prefs
from .subtitle_backends import merge_subtitle_config
from .subtitle_codec import DISPLAY_MODES, find_cue_at, format_ass_overlay
from .thumbnails import extract_frame
from .win32_ui import apply_tk_titlebar_dark

DARK_BG = '#0D1117'
DARK_PANEL = '#141A24'
DARK_SURFACE = '#1D2534'
DARK_HOVER = '#273247'
DARK_BORDER = '#2B364B'
DARK_TEXT = '#ECF1F9'
DARK_MUTED = '#8A97AC'
DARK_ACCENT = '#6378F5'
DARK_ACCENT_ACTIVE = '#5166E6'
DARK_ROSE = '#FB7185'
DARK_AMBER = '#FBBF24'


def _apply_dark_titlebar(window):
    """Enable native Windows 10/11 dark titlebar on a Tk window when available."""
    apply_tk_titlebar_dark(window, True)


def _configure_player_styles(widget):
    style = ttk.Style(widget)
    style.configure('Player.TFrame', background=DARK_BG)
    style.configure('Player.Panel.TFrame', background=DARK_PANEL)
    style.configure('Player.TPanedwindow', background=DARK_BG)
    style.configure('Player.TLabel', background=DARK_BG, foreground=DARK_TEXT, font=('Microsoft YaHei UI', 10))
    style.configure('Player.Heading.TLabel', background=DARK_BG, foreground=DARK_TEXT, font=('Microsoft YaHei UI', 12, 'bold'))
    style.configure('Player.Panel.TLabel', background=DARK_PANEL, foreground=DARK_TEXT, font=('Microsoft YaHei UI', 10))
    style.configure('Player.Muted.TLabel', background=DARK_PANEL, foreground=DARK_MUTED, font=('Microsoft YaHei UI', 9))
    style.configure('Player.DockMuted.TLabel', background=DARK_BG, foreground=DARK_MUTED, font=('Microsoft YaHei UI', 9))
    style.configure(
        'Player.TButton', background=DARK_SURFACE, foreground=DARK_TEXT,
        bordercolor=DARK_BORDER, borderwidth=0, relief='flat', padding=(11, 7),
        font=('Microsoft YaHei UI', 9),
    )
    style.map(
        'Player.TButton',
        background=[('active', DARK_HOVER), ('disabled', '#161C26')],
        foreground=[('disabled', '#535F73')],
    )
    style.configure(
        'Player.Primary.TButton', background=DARK_ACCENT, foreground='white',
        bordercolor=DARK_ACCENT, borderwidth=0, relief='flat', padding=(12, 7),
        font=('Microsoft YaHei UI', 9, 'bold'),
    )
    style.map(
        'Player.Primary.TButton',
        background=[('active', DARK_ACCENT_ACTIVE), ('disabled', '#313C66')],
        foreground=[('disabled', '#9AA6C7')],
    )
    style.configure(
        'Player.Liked.TButton', background='#351B26', foreground=DARK_ROSE,
        bordercolor='#632A3D', borderwidth=0, relief='flat', padding=(11, 7),
        font=('Microsoft YaHei UI', 9, 'bold'),
    )
    style.map('Player.Liked.TButton', background=[('active', '#472232')])
    style.configure(
        'Player.Milked.TButton', background='#352915', foreground=DARK_AMBER,
        bordercolor='#6B4E1B', borderwidth=0, relief='flat', padding=(11, 7),
        font=('Microsoft YaHei UI', 9, 'bold'),
    )
    style.map('Player.Milked.TButton', background=[('active', '#473619')])
    style.configure(
        'Player.LoopActive.TButton', background='#143A3B', foreground='#5CE1C6',
        bordercolor='#2A6E70', borderwidth=0, relief='flat', padding=(11, 7),
        font=('Microsoft YaHei UI', 9, 'bold'),
    )
    style.map('Player.LoopActive.TButton', background=[('active', '#1A4E50')])
    style.configure(
        'Player.TEntry', fieldbackground=DARK_SURFACE, foreground=DARK_TEXT,
        insertcolor=DARK_TEXT, bordercolor=DARK_BORDER, padding=7,
    )
    style.configure(
        'Player.TCombobox', fieldbackground=DARK_SURFACE, foreground=DARK_TEXT,
        background=DARK_SURFACE, bordercolor=DARK_BORDER, arrowcolor=DARK_MUTED, padding=5,
    )
    style.map(
        'Player.TCombobox',
        fieldbackground=[('readonly', DARK_SURFACE)],
        foreground=[('readonly', DARK_TEXT)],
        selectbackground=[('readonly', DARK_SURFACE)],
        selectforeground=[('readonly', DARK_TEXT)],
    )
    style.configure('Player.TNotebook', background=DARK_PANEL, borderwidth=0, tabmargins=(6, 6, 6, 0))
    style.configure(
        'Player.TNotebook.Tab', background=DARK_BG, foreground=DARK_MUTED,
        padding=(12, 7), borderwidth=0, font=('Microsoft YaHei UI', 9),
    )
    style.map(
        'Player.TNotebook.Tab',
        background=[('selected', DARK_SURFACE), ('active', DARK_HOVER)],
        foreground=[('selected', DARK_TEXT), ('active', DARK_TEXT)],
    )
    style.configure(
        'Player.Treeview', rowheight=34, background=DARK_BG, fieldbackground=DARK_BG,
        foreground=DARK_TEXT, borderwidth=0, font=('Microsoft YaHei UI', 9),
    )
    style.map('Player.Treeview', background=[('selected', '#263459')], foreground=[('selected', '#FFFFFF')])
    style.configure(
        'Player.Treeview.Heading', background=DARK_SURFACE, foreground=DARK_MUTED,
        padding=(8, 7), borderwidth=0, font=('Microsoft YaHei UI', 9),
    )
    style.map('Player.Treeview.Heading', background=[('active', DARK_HOVER)])
    style.configure(
        'Player.Covers.Treeview', rowheight=54, background=DARK_BG, fieldbackground=DARK_BG,
        foreground=DARK_TEXT, borderwidth=0, font=('Microsoft YaHei UI', 9),
    )
    style.map('Player.Covers.Treeview', background=[('selected', '#263459')], foreground=[('selected', '#FFFFFF')])
    style.configure(
        'Player.TRadiobutton', background=DARK_PANEL, foreground=DARK_MUTED,
        indicatorcolor=DARK_SURFACE, font=('Microsoft YaHei UI', 9),
    )
    style.map('Player.TRadiobutton', background=[('active', DARK_PANEL)], foreground=[('selected', DARK_TEXT)])
    style.configure('Player.Vertical.TScrollbar', background='#2E3B52', troughcolor=DARK_PANEL, borderwidth=0, arrowsize=10)
    style.layout('Player.Vertical.TScrollbar', [('Vertical.Scrollbar.trough', {'sticky': 'ns', 'children': [
        ('Vertical.Scrollbar.thumb', {'expand': '1', 'sticky': 'nswe'})]})])


class CinemaSlider(tk.Canvas):
    """Sleek custom-drawn dark-cinema slider (for seekbar with marker dots & volume)."""
    def __init__(self, parent, *, maximum=1.0, value=0.0, width=None, height=22,
                 fill_color=DARK_ACCENT, on_start=None, on_change=None, on_commit=None, bg=DARK_BG):
        kwargs = {'height': height, 'bg': bg, 'highlightthickness': 0, 'cursor': 'hand2'}
        if width is not None:
            kwargs['width'] = width
        super().__init__(parent, **kwargs)
        self._max = max(1e-6, float(maximum))
        self._value = max(0.0, min(self._max, float(value)))
        self._fill_color = fill_color
        self._on_start = on_start
        self._on_change = on_change
        self._on_commit = on_commit
        self._hover = False
        self._dragging = False
        self._markers = []
        self._loop = (None, None, False)
        self._pad = 9
        self.bind('<Configure>', lambda _: self._redraw())
        self.bind('<Enter>', self._on_enter)
        self.bind('<Leave>', self._on_leave)
        self.bind('<ButtonPress-1>', self._press)
        self.bind('<B1-Motion>', self._motion)
        self.bind('<ButtonRelease-1>', self._release)

    def set_max(self, maximum):
        new_max = max(1e-6, float(maximum))
        new_val = min(self._value, new_max)
        if abs(new_max - self._max) < 1e-4 and abs(new_val - self._value) < 1e-4:
            return
        self._max = new_max
        self._value = new_val
        self._redraw()

    def set_value(self, value):
        new_val = max(0.0, min(self._max, float(value)))
        if abs(new_val - self._value) < 1e-4:
            return
        self._value = new_val
        self._redraw()

    def set_range_value(self, maximum, value):
        new_max = max(1e-6, float(maximum))
        new_val = max(0.0, min(new_max, float(value)))
        if abs(new_max - self._max) < 1e-4 and abs(new_val - self._value) < 1e-4:
            return
        self._max = new_max
        self._value = new_val
        self._redraw()

    def set_markers(self, fractions):
        self._markers = [f for f in (fractions or ()) if 0.0 <= f <= 1.0]
        self._redraw()

    def set_loop(self, a_frac, b_frac, active=False):
        a = None if a_frac is None else max(0.0, min(1.0, float(a_frac)))
        b = None if b_frac is None else max(0.0, min(1.0, float(b_frac)))
        self._loop = (a, b, bool(active))
        self._redraw()

    def _x_to_value(self, x):
        w = max(1, self.winfo_width() - 2 * self._pad)
        frac = max(0.0, min(1.0, (x - self._pad) / w))
        return frac * self._max

    def _on_enter(self, _):
        self._hover = True
        self._redraw()

    def _on_leave(self, _):
        self._hover = False
        self._redraw()

    def _press(self, event):
        self._dragging = True
        val = self._x_to_value(event.x)
        self._value = val
        self._redraw()
        if self._on_start:
            self._on_start(val)
        if self._on_change:
            self._on_change(val)
        return 'break'

    def _motion(self, event):
        if not self._dragging:
            return
        val = self._x_to_value(event.x)
        self._value = val
        self._redraw()
        if self._on_change:
            self._on_change(val)
        return 'break'

    def _release(self, event):
        if not self._dragging:
            return
        val = self._x_to_value(event.x)
        self._value = val
        self._dragging = False
        self._redraw()
        if self._on_commit:
            self._on_commit(val)
        return 'break'

    def _redraw(self):
        if not self.winfo_exists():
            return
        w = max(40, self.winfo_width())
        h = max(16, self.winfo_height())
        cy = h / 2.0
        x0 = self._pad
        x1 = max(x0 + 4, w - self._pad)
        span = x1 - x0
        frac = max(0.0, min(1.0, self._value / self._max))
        cx = x0 + span * frac
        thick = 5 if (self._hover or self._dragging) else 3.5

        self.delete('all')
        self.create_line(x0, cy, x1, cy, fill='#273247', width=thick, capstyle='round')
        la, lb, lactive = self._loop
        if la is not None and lb is not None and lb > la:
            ax = x0 + span * la
            bx = x0 + span * lb
            band_color = '#5CE1C6' if lactive else '#2E5E63'
            self.create_line(ax, cy, bx, cy, fill=band_color, width=thick + 2, capstyle='butt')
        if cx > x0:
            self.create_line(x0, cy, cx, cy, fill=self._fill_color, width=thick, capstyle='round')
        if la is not None:
            ax = x0 + span * la
            self.create_line(ax, cy - 6, ax, cy + 6, fill='#5CE1C6', width=2)
        if lb is not None:
            bx = x0 + span * lb
            self.create_line(bx, cy - 6, bx, cy + 6, fill='#5CE1C6', width=2)
        for mf in self._markers:
            mx = x0 + span * mf
            self.create_oval(mx - 2.5, cy - 2.5, mx + 2.5, cy + 2.5, fill=DARK_AMBER, outline=DARK_BG, width=1)
        r = 6.5 if (self._hover or self._dragging) else 4.5
        self.create_oval(cx - r, cy - r, cx + r, cy + r, fill='#FFFFFF', outline=self._fill_color, width=2)


class Player(tk.Toplevel):
    def __init__(self, app, video_id, *, start_at=None, playlist_ids=None):
        super().__init__(app.root)
        self.app = app
        self.engine = None
        self.current = None
        self.ready = False
        self.loading = False
        self.closed = False
        self.dragging = False
        self.full = False
        self.full_dock_shown = False
        self.full_dock_until = 0.0
        self.job = None
        self.last_save = time.monotonic()
        self._last_saved_state = None
        self._last_time_text = ''
        self._last_pause_text = ''
        self.load_started = 0.0
        self.position = 0
        self.duration = 0
        self.muted = False
        self.playlist = []
        self.custom_playlist_ids = list(playlist_ids) if playlist_ids else None
        self.before_like = None
        self.before_like_video = None
        self.is_dark_theme = True
        self.ai_sub_mode = 'off'
        self.ai_sub_lang = 'auto'
        self.ai_sub_cues = []
        self.ai_sub_complete = False
        self.ai_sub_status = 'idle'
        self._last_overlay_ass = ''
        self._last_sub_hb = 0.0
        self.title('学迹 · 沉浸播放')
        prefs = getattr(app, 'prefs', {})
        self.geometry(prefs.get('player_geometry', '1180x740'))
        self.minsize(960, 600)
        self.configure(bg=DARK_BG)
        self.protocol('WM_DELETE_WINDOW', self.close)
        try:
            _configure_player_styles(self)
            self.build()
            self.update_idletasks()
            _apply_dark_titlebar(self)
            self.engine = MPV(self.surface.winfo_id())
            self.bind('<F11>', lambda _: self.toggle_fullscreen())
            self.bind('<Escape>', lambda _: self.toggle_fullscreen() if self.full else None)
            self.bind('<space>', self.space)
            self.bind('<Left>', lambda event: self.seek_key(event, -5))
            self.bind('<Right>', lambda event: self.seek_key(event, 5))
            self.bind('<Up>', lambda event: self.volume_key(event, 5))
            self.bind('<Down>', lambda event: self.volume_key(event, -5))
            self.bind('<KeyPress-f>', lambda event: self.fullscreen_key(event))
            self.bind('<KeyPress-F>', lambda event: self.fullscreen_key(event))
            self.bind('<KeyPress-m>', lambda event: self.mute_key(event))
            self.bind('<KeyPress-M>', lambda event: self.mute_key(event))
            self.bind('<Control-m>', lambda event: self.milk_key(event))
            self.bind('<Control-M>', lambda event: self.milk_key(event))
            self.bind('<KeyPress-k>', lambda event: self.milk_key(event))
            self.bind('<KeyPress-K>', lambda event: self.milk_key(event))
            self.bind('<bracketleft>', lambda event: self.loop_key(event, 'a'))
            self.bind('<bracketright>', lambda event: self.loop_key(event, 'b'))
            self.bind('<backslash>', lambda event: self.loop_key(event, 'toggle'))
            self.bind('<BackSpace>', lambda event: self.loop_key(event, 'clear'))
            self.send('set', 'volume', float(self.volume.get()))
            self.send('set', 'speed', self.speed.get())
            self.load(video_id, start_at=start_at)
            self.job = self.after(100, self.tick)
        except Exception:
            if self.engine:
                self.engine.close()
            self.destroy()
            raise

    def build(self):
        self.header = ttk.Frame(self, padding=(18, 12, 18, 10), style='Player.TFrame')
        self.header.pack(fill='x')
        self.name = tk.StringVar(value='正在打开视频…')
        ttk.Label(
            self.header, textvariable=self.name, style='Player.TLabel',
            font=('Microsoft YaHei UI', 13, 'bold'), wraplength=840,
        ).pack(side='left')
        ttk.Button(self.header, text='⛶ 全屏 F11', style='Player.TButton', takefocus=False, command=self.toggle_fullscreen).pack(side='right')

        self.body = ttk.Panedwindow(self, orient='horizontal', style='Player.TPanedwindow')
        self.body.pack(fill='both', expand=True, padx=16, pady=(0, 14))
        self.left_pane = ttk.Frame(self.body, style='Player.TFrame')
        left = self.left_pane
        self.side = ttk.Frame(self.body, width=290, padding=(12, 0, 0, 0), style='Player.TFrame')
        self.body.add(left, weight=1)
        self.body.add(self.side, weight=0)

        self.surface = tk.Frame(left, bg='#05070B', width=760, height=430, takefocus=True)
        self.surface.pack(fill='both', expand=True)
        self.surface.bind('<Button-1>', lambda _: self.surface.focus_set())
        self.surface.bind('<Double-1>', lambda _: self.toggle_fullscreen())

        self.dock = ttk.Frame(left, style='Player.TFrame', padding=(2, 8, 2, 0))
        self.dock.pack(fill='x')

        self.progress = tk.DoubleVar(value=0)
        self.seek = CinemaSlider(
            self.dock, maximum=1.0, value=0.0, height=22,
            on_start=self._on_seek_start, on_change=self._on_seek_change, on_commit=self._on_seek_commit,
        )
        self.seek.pack(fill='x')

        timing = ttk.Frame(self.dock, padding=(4, 0, 4, 8), style='Player.TFrame')
        timing.pack(fill='x')
        self.time_var = tk.StringVar(value='0:00 / 0:00')
        self.status = tk.StringVar(value='准备播放')
        ttk.Label(timing, textvariable=self.time_var, style='Player.DockMuted.TLabel').pack(side='left')
        ttk.Label(timing, textvariable=self.status, style='Player.DockMuted.TLabel').pack(side='right')

        controls = ttk.Frame(self.dock, padding=(0, 0, 0, 8), style='Player.TFrame')
        controls.pack(fill='x')
        self.prev = ttk.Button(controls, text='⏮ 上一集', width=8, style='Player.TButton', takefocus=False, command=lambda: self.adjacent(-1))
        self.prev.pack(side='left')
        self.pause = ttk.Button(controls, text='❚❚ 暂停', width=8, style='Player.Primary.TButton', takefocus=False, command=self.toggle_pause)
        self.pause.pack(side='left', padx=6)
        self.next = ttk.Button(controls, text='下一集 ⏭', width=8, style='Player.TButton', takefocus=False, command=lambda: self.adjacent(1))
        self.next.pack(side='left')
        for button in (self.prev, self.pause, self.next):
            button.bind('<KeyPress-space>', self.space)

        self.cover_button = ttk.Button(controls, text='设为封面', style='Player.TButton', takefocus=False, state='disabled', command=self.save_cover)
        self.cover_button.pack(side='left', padx=6)
        self.full_btn = ttk.Button(controls, text='全屏', width=6, style='Player.TButton', takefocus=False, command=self.toggle_fullscreen)
        self.full_btn.pack(side='right', padx=(6, 0))
        self.sub_btn = ttk.Button(controls, text='字幕 ▾', width=7, style='Player.TButton', takefocus=False, command=self.show_subtitle_menu)
        self.sub_btn.pack(side='right', padx=(6, 0))
        self.audio_btn = ttk.Button(controls, text='音轨 ▾', width=7, style='Player.TButton', takefocus=False, command=self.show_audio_menu)
        self.audio_btn.pack(side='right')

        prefs = getattr(self.app, 'prefs', {})
        saved_speed = str(prefs.get('player_speed', '1.0'))
        if saved_speed not in ('0.5', '0.75', '1.0', '1.25', '1.5', '1.75', '2.0', '3.0'):
            saved_speed = '1.0'
        self.speed = tk.StringVar(value=saved_speed)
        speed = ttk.Combobox(
            controls, textvariable=self.speed,
            values=['0.5', '0.75', '1.0', '1.25', '1.5', '1.75', '2.0', '3.0'],
            state='readonly', width=5, style='Player.TCombobox',
        )
        speed.pack(side='right', padx=8)
        speed.bind('<<ComboboxSelected>>', self.on_speed_selected)
        ttk.Label(controls, text='倍速', style='Player.DockMuted.TLabel').pack(side='right')

        audio = ttk.Frame(self.dock, style='Player.TFrame')
        audio.pack(fill='x')
        self.mute_btn = ttk.Button(audio, text='🔊 音量', width=7, style='Player.TButton', takefocus=False, command=self.toggle_mute)
        self.mute_btn.pack(side='left')
        saved_vol = max(0.0, min(100.0, float(prefs.get('player_volume', 70))))
        self.volume = tk.DoubleVar(value=saved_vol)
        self.vol_slider = CinemaSlider(
            audio, maximum=100.0, value=saved_vol, width=130, height=22,
            fill_color='#5CE1C6', on_change=self._on_vol_slider, on_commit=self._on_vol_slider,
        )
        self.vol_slider.pack(side='left', padx=8)
        self.vol_label = ttk.Label(audio, text=f'{int(round(saved_vol))}%', style='Player.DockMuted.TLabel', width=4)
        self.vol_label.pack(side='left')
        ttk.Label(audio, text='空格暂停 · ←→ 5秒 · ↑↓ 音量 · K/Ctrl+M 牛奶 · [/]/\\ A-B循环 · F 全屏', style='Player.DockMuted.TLabel').pack(side='right')

        tag_bar = ttk.Frame(self.dock, style='Player.TFrame')
        tag_bar.pack(fill='x', pady=(8, 0))
        self._menu_opts = dict(
            tearoff=False, bg=DARK_PANEL, fg=DARK_TEXT,
            activebackground='#263459', activeforeground='#FFFFFF',
            relief='flat', bd=1,
        )
        self.like_button = ttk.Button(tag_bar, text='♡ 喜欢', style='Player.TButton', takefocus=False, command=self.toggle_like, state='disabled')
        self.like_menu = tk.Menu(self, **self._menu_opts)
        self.app.add_like_count_menu(self.like_menu, player=self)
        self.like_menu.add_command(label='不喜欢（清零）', command=lambda: self.toggle_like(False))
        self.like_button.bind('<Button-3>', lambda e: self.like_menu.tk_popup(e.x_root, e.y_root))
        self.like_button.pack(side='left', padx=(0, 6))

        self.milk_button = ttk.Button(tag_bar, text='🥛 牛奶', style='Player.TButton', takefocus=False, command=self.record_milk, state='disabled')
        self.milk_button.pack(side='left', padx=(0, 6))
        ttk.Button(tag_bar, text='打标签', style='Player.TButton', takefocus=False, command=self.edit_tags).pack(side='left')
        self.tag_text = tk.StringVar(self)
        ttk.Label(tag_bar, textvariable=self.tag_text, style='Player.DockMuted.TLabel', wraplength=410).pack(side='left', padx=10)

        self.loop_bar = LoopBar(self.dock, self)
        self.loop_bar.pack(fill='x')

        self.notebook = ttk.Notebook(self.side, style='Player.TNotebook')
        self.notebook.pack(fill='both', expand=True)
        listing = ttk.Frame(self.notebook, padding=10, style='Player.Panel.TFrame')
        notes = ttk.Frame(self.notebook, padding=10, style='Player.Panel.TFrame')
        self.notebook.add(listing, text='当前文件夹')
        self.notebook.add(notes, text='独立备注')
        self.markers_panel = MarkerPanel(self.notebook, self)
        self.notebook.add(self.markers_panel, text='片段标记')

        self.path_var = tk.StringVar()
        ttk.Label(listing, textvariable=self.path_var, wraplength=245, style='Player.Muted.TLabel').pack(anchor='w', pady=(0, 10))
        saved_mode = prefs.get('player_list_mode', '文字列表')
        if saved_mode not in ('文字列表', '封面列表'):
            saved_mode = '文字列表'
        self.list_mode = tk.StringVar(self, saved_mode)
        modes = ttk.Frame(listing, style='Player.Panel.TFrame')
        modes.pack(fill='x', pady=(0, 6))
        for name in ('文字列表', '封面列表'):
            ttk.Radiobutton(
                modes, text=name, value=name, variable=self.list_mode,
                style='Player.TRadiobutton', command=self.change_list_mode,
            ).pack(side='left', padx=(0, 10))
        self.return_button = ttk.Button(listing, text='返回原位置', style='Player.TButton', command=self.return_before_like, state='disabled')
        self.return_button.pack(anchor='w', pady=(0, 6))

        self.track_tree = ttk.Treeview(
            listing, show='tree', selectmode='browse',
            style='Player.Covers.Treeview' if saved_mode == '封面列表' else 'Player.Treeview',
        )
        self.track_tree.column('#0', width=210, minwidth=100)
        self.track_scroll = ttk.Scrollbar(listing, command=self.track_tree.yview, style='Player.Vertical.TScrollbar')
        self.track_tree.configure(yscrollcommand=self.playlist_scrolled)
        self.track_scroll.pack(side='right', fill='y')
        self.track_tree.pack(fill='both', expand=True)
        self.track_tree.bind('<Double-1>', self.play_selected)
        self.track_tree.bind('<Return>', self.play_selected)
        self.track_menu = tk.Menu(
            self, tearoff=False, bg=DARK_PANEL, fg=DARK_TEXT,
            activebackground='#263459', activeforeground='#FFFFFF', relief='flat', bd=1,
        )
        self.track_tree.bind('<Button-3>', self.track_like_menu)
        self.track_images = {}
        self.image_job = None

        ttk.Label(notes, text='备注与标签分开保存', style='Player.Muted.TLabel').pack(anchor='w', pady=(0, 8))
        self.note_text = tk.Text(
            notes, width=27, height=10, wrap='word', relief='flat', padx=10, pady=10,
            state='disabled', bg=DARK_BG, fg=DARK_TEXT, insertbackground=DARK_TEXT,
            highlightthickness=1, highlightbackground=DARK_BORDER,
        )
        self.note_text.pack(fill='both', expand=True)
        ttk.Button(notes, text='编辑本视频备注', style='Player.Primary.TButton', command=self.edit_note).pack(fill='x', pady=(10, 0))

    def _notify_app(self, kind, video_id=None):
        if hasattr(self.app, 'notify_change'):
            self.app.notify_change(kind, video_id)

    def send(self, *args):
        if self.engine and not self.closed:
            try:
                self.engine.command(*args)
            except RuntimeError as exc:
                self.status.set(str(exc))

    def on_speed_selected(self, _=None):
        self.send('set', 'speed', self.speed.get())
        self.surface.focus_set()

    def _on_vol_slider(self, value):
        self.volume.set(value)
        self.on_volume_change(value)

    def on_volume_change(self, value):
        vol = max(0.0, min(100.0, float(value)))
        self.vol_label.configure(text=f'{int(round(vol))}%')
        if hasattr(self, 'vol_slider'):
            self.vol_slider.set_value(vol)
        if self.muted and vol > 0:
            self.muted = False
            self.mute_btn.configure(text='🔊 音量')
            self.send('set', 'mute', 'no')
        self.send('set', 'volume', vol)

    def toggle_mute(self):
        self.muted = not self.muted
        self.mute_btn.configure(text='🔇 静音' if self.muted else '🔊 音量')
        self.send('set', 'mute', 'yes' if self.muted else 'no')
        self.status.set('已静音' if self.muted else f'音量 {int(round(self.volume.get()))}%')

    def sync_seek_markers(self):
        if not hasattr(self, 'seek') or not self.current:
            return
        if self.duration <= 0:
            self.seek.set_markers([])
            return
        fracs = [m['time'] / self.duration for m in self.markers_panel.rows if 0 <= m['time'] <= self.duration]
        self.seek.set_markers(fracs)

    def sync_seek_loop(self, a, b, active):
        if not hasattr(self, 'seek'):
            return
        if self.duration <= 0 or (a is None and b is None):
            self.seek.set_loop(None, None, False)
            return
        af = None if a is None else (a / self.duration)
        bf = None if b is None else (b / self.duration)
        self.seek.set_loop(af, bf, active)

    def load(self, video_id, *, start_at=None, playlist_ids=None):
        if playlist_ids is not None:
            self.custom_playlist_ids = list(playlist_ids) if playlist_ids else None
        if self.ready and self.current and self.current['id'] == video_id:
            if start_at is not None:
                self.seek_to(start_at)
                self.status.set(f'已跳转到 {clock_text(start_at)}')
            else:
                self.status.set('当前已在播放此视频')
            return True
        if self.loading and self.current and self.current['id'] == video_id and time.monotonic() - self.load_started < 2.0:
            self.status.set('正在加载，请稍候…')
            return
        video = self.app.store.video(video_id)
        path = resolve_video(video['root'], video['relative_path'])
        if not path.is_file():
            messagebox.showinfo('视频暂不可用', '请接入对应硬盘，或在资料库中重新定位文件。', parent=self)
            return
        self.save_progress()
        self._stop_ai_subtitles(clear_overlay=True)
        if self.current and (self.current['source_id'], self.current['relative_path'].rpartition('/')[0]) != (
                video['source_id'], video['relative_path'].rpartition('/')[0]):
            self.before_like = None
            self.before_like_video = None
            self.return_button.configure(state='disabled')
        self.current = video
        self.show_like(video['favorite'])
        self.show_milk(video['id'])
        self.ready = False
        self.loading = True
        self.load_started = time.monotonic()
        self._last_saved_state = None
        self.cover_button.configure(state='disabled')
        self.position = self.duration = 0
        self.seek.set_range_value(1.0, 0.0)
        self.seek.set_markers([])
        if hasattr(self, 'loop_bar'):
            self.loop_bar.clear()
        self.name.set(video['name'])
        self.title(video['name'] + ' · 学迹')
        self.status.set('正在加载…')
        folder = video['relative_path'].rpartition('/')[0]
        self.path_var.set(video['source_name'] + ' / ' + (folder or '根目录'))
        self.rebuild_playlist()
        self.tag_text.set(' · '.join(video['tags']) or '暂无标签')
        self.show_note()
        self.markers_panel.refresh(sync=True)
        if start_at is not None and start_at >= 0:
            start = float(start_at)
        else:
            progress = self.app.store.playback(video_id)
            start = progress['position'] if progress else 0
            if progress and progress['duration'] and start >= progress['duration'] - 3:
                start = 0
        self.resume_start = start
        self._load_cached_ai_subtitles(video['id'])
        self.engine.load(path, start)
        return True

    def rebuild_playlist(self):
        video = self.current
        video_id = video['id']
        if self.custom_playlist_ids and video_id in self.custom_playlist_ids and hasattr(self.app.store, 'videos_by_ids'):
            self.playlist = self.app.store.videos_by_ids(self.custom_playlist_ids)
            if hasattr(self, 'notebook'):
                self.notebook.tab(0, text=f'当前列表 ({len(self.playlist)})')
        else:
            self.custom_playlist_ids = None
            folder = video['relative_path'].rpartition('/')[0]
            self.playlist = self.app.store.videos(source_id=video['source_id'], folder=folder or None, recursive=False)
            self.playlist.sort(key=lambda row: -row['favorite'])
            if hasattr(self, 'notebook'):
                self.notebook.tab(0, text='当前文件夹')
        self.track_tree.delete(*self.track_tree.get_children())
        self.track_images.clear()
        selected = 0
        for index, row in enumerate(self.playlist):
            self.track_tree.insert(
                '', 'end', iid=str(row['id']),
                text=(f'♥{row["favorite"]} ' if row['favorite'] else '') + ('△ ' if row['missing'] else '') + row['name'],
            )
            if row['id'] == video_id:
                selected = index
        if self.track_tree.exists(str(video_id)):
            self.track_tree.selection_set(str(video_id))
            self.track_tree.focus(str(video_id))
            self.track_tree.see(str(video_id))
        self.schedule_track_images()
        self.prev.configure(state='normal' if selected else 'disabled')
        self.next.configure(state='normal' if selected < len(self.playlist) - 1 else 'disabled')

    def show_like(self, liked):
        self.like_button.configure(
            text=f'♥ 喜欢 {liked}' if liked else '♡ 喜欢',
            style='Player.Liked.TButton' if liked else 'Player.TButton',
            state='normal',
        )

    def show_milk(self, video_id):
        counts = self.app.store.video_milk_counts(video_id)
        year_c, total_c = counts['year'], counts['total']
        if total_c == 0:
            label = '🥛 牛奶'
        elif year_c == total_c:
            label = f'🥛 牛奶 {year_c}'
        else:
            label = f'🥛 本年{year_c}/总{total_c}'
        self.milk_button.configure(
            text=label,
            style='Player.Milked.TButton' if total_c > 0 else 'Player.TButton',
            state='normal',
        )

    def record_milk(self):
        if not self.current or self.closed:
            return
        vid = self.current['id']
        pos = max(0.0, float(self.position)) if self.ready else 0.0
        counts = self.app.store.video_milk_counts(vid)
        dlg = MilkDialog(self, self.current['name'], position=pos, counts=counts)
        if dlg.result is None:
            return
        try:
            self.app.store.add_milk_log(vid, position=pos, note=dlg.result, recorded_at=dlg.recorded_at)
        except ValueError as exc:
            messagebox.showerror('记录失败', str(exc), parent=self)
            return
        updated = self.app.store.video_milk_counts(vid)
        self.show_milk(vid)
        when_tip = f'（{dlg.recorded_at[:16].replace("T", " ")}）' if dlg.recorded_at else f'（{clock_text(pos)}）'
        self.status.set(f'🥛 已记录一杯牛奶{when_tip}· 本视频今年第 {updated["year"]} 杯')
        if hasattr(self.app, 'refresh_milk_views'):
            self.app.refresh_milk_views()
        self._notify_app('milk', vid)

    def sync_like(self, *, rebuild=True):
        if self.current and not self.closed:
            self.show_like(self.app.store.is_favorite(self.current['id']))
            self.show_milk(self.current['id'])
            if rebuild:
                self.rebuild_playlist()

    def remember_before_like(self, video_id):
        tree = self.track_tree
        items = tree.get_children()
        if not items:
            return
        top = min(len(items) - 1, round(tree.yview()[0] * len(items)))
        anchor = top
        if items[top] == str(video_id) and len(items) > 1:
            anchor = top + 1 if top + 1 < len(items) else top - 1
        following = tree.next(str(video_id)) if tree.exists(str(video_id)) else ''
        self.before_like = (items[anchor], anchor - top, top, following)
        self.return_button.configure(state='normal', text='返回并播放下一集' if following else '返回原位置')

    def return_before_like(self):
        if self.before_like is None:
            return
        tree = self.track_tree
        anchor, offset, top, following = self.before_like
        if following and tree.exists(following):
            if not self.load(int(following)):
                return
        elif following:
            self.status.set('原来的下一集已移出列表，已返回原位置。')
        items = tree.get_children()
        if items:
            if tree.exists(anchor):
                top = tree.index(anchor) - offset
            tree.yview_moveto(max(0, top) / len(items))
            self.schedule_track_images()
        self.before_like = None
        self.return_button.configure(state='disabled', text='返回原位置')

    def track_like_menu(self, event):
        item = self.track_tree.identify_row(event.y)
        if not item:
            return
        self.track_menu.delete(0, 'end')
        self.track_menu.add_command(label='喜欢 +1', command=lambda: self.toggle_like(True, int(item)))
        self.app.add_like_count_menu(self.track_menu, vid=int(item), player=self)
        self.track_menu.add_command(label='不喜欢（清零）', command=lambda: self.toggle_like(False, int(item)))
        self.track_menu.tk_popup(event.x_root, event.y_root)

    def toggle_like(self, add=True, video_id=None):
        if not self.current or self.closed:
            return
        vid = video_id if video_id is not None else self.current['id']
        self.app.flush_editor()
        if self.before_like is None or self.before_like_video != vid:
            self.remember_before_like(vid)
            self.before_like_video = vid
        if add:
            self.app.store.add_like([vid])
        else:
            self.app.store.set_favorite([vid], False)
        self.show_like(self.app.store.is_favorite(self.current['id']))
        self.app.refresh_all()
        self._notify_app('like', vid)

    def edit_tags(self):
        if not self.current:
            return
        self.app.flush_editor()
        vid = self.current['id']
        store = self.app.store
        result = TagDialog(self, [tag for tag, _ in store.tags()], initial=store.video(vid)['tags']).result
        if result is not None:
            video = store.video(vid)
            store.edit_video(vid, result, video['notes'], video['state'])
            self.tag_text.set(' · '.join(result) or '暂无标签')
            if hasattr(self.app, 'refresh_videos'):
                self.app.refresh_videos()
            self._notify_app('tags', vid)

    def change_list_mode(self):
        covers = self.list_mode.get() == '封面列表'
        self.track_tree.configure(style='Player.Covers.Treeview' if covers else 'Player.Treeview')
        if self.current:
            self.track_tree.see(str(self.current['id']))
        self.schedule_track_images()

    def playlist_scrolled(self, first, last):
        self.track_scroll.set(first, last)
        self.schedule_track_images()

    def schedule_track_images(self):
        if self.image_job is None and not self.closed:
            self.image_job = self.after_idle(self.paint_track_images)

    def paint_track_images(self):
        self.image_job = None
        visible = set()
        if self.list_mode.get() == '封面列表':
            tree = self.track_tree
            visible = {tree.identify_row(y) for y in range(0, tree.winfo_height(), 12)}
            visible.add(tree.identify_row(max(0, tree.winfo_height() - 1)))
            visible.discard('')
        for item in self.track_images.keys() - visible:
            if self.track_tree.exists(item):
                self.track_tree.item(item, image='')
            del self.track_images[item]
        for item in visible - self.track_images.keys():
            pair = self.app.cached_image(int(item))
            image = pair[1] if pair else self.app.placeholder
            self.track_images[item] = image
            self.track_tree.item(item, image=image)

    def show_note(self):
        self.note_text.configure(state='normal')
        self.note_text.delete('1.0', 'end')
        self.note_text.insert('1.0', self.app.store.video(self.current['id'])['notes'])
        self.note_text.configure(state='disabled')

    def edit_note(self):
        if not self.current:
            return
        self.app.flush_editor()
        video = self.app.store.video(self.current['id'])
        value = NotesDialog(self, video['name'], initial=video['notes']).result
        if value is not None:
            self.app.flush_editor()
            self.app.store.set_notes(video['id'], value)
            self.app.refresh_videos()
            self.show_note()
            self._notify_app('notes', video['id'])

    def tick(self):
        if self.closed:
            return
        for kind, value in self.engine.poll():
            if kind == 'loaded':
                if self.loading:
                    self.app.record_video_open(self.current['id'])
                    self._notify_app('open', self.current['id'])
                self.ready = True
                self.loading = False
                self.position = self.resume_start
                self.send('set', 'speed', self.speed.get())
                self.send('set', 'volume', float(self.volume.get()))
                self.send('set', 'mute', 'yes' if self.muted else 'no')
                self.send('set', 'pause', 'no')
                self.status.set('已继续上次进度' if self.resume_start else '正在播放')
            elif kind == 'error':
                self.status.set('播放失败：' + str(value))
                self.loading = False
                self.ready = False
            elif kind == 'warning':
                self.status.set('操作未完成：' + str(value))
        values = self.engine.values
        self.cover_button.configure(state='normal' if self.ready and values.get('pause') else 'disabled')
        if self.ready:
            prev_dur = self.duration
            self.position = values.get('time-pos', self.position)
            self.duration = values.get('duration', self.duration)
            if self.duration > 0:
                if abs(self.duration - prev_dur) > 0.5:
                    self.seek.set_max(self.duration)
                    self.sync_seek_markers()
                    if hasattr(self, 'loop_bar'):
                        self.sync_seek_loop(self.loop_bar.a, self.loop_bar.b, self.loop_bar.active)
                if not self.dragging:
                    self.progress.set(self.position)
                    self.seek.set_range_value(self.duration, self.position)
            elif not self.dragging:
                self.progress.set(self.position)
                self.seek.set_value(self.position)
            t_text = clock_text(self.position) + ' / ' + clock_text(self.duration)
            if t_text != self._last_time_text:
                self._last_time_text = t_text
                self.time_var.set(t_text)
            p_text = '▶ 播放' if values.get('pause') else '❚❚ 暂停'
            if p_text != self._last_pause_text:
                self._last_pause_text = p_text
                self.pause.configure(text=p_text)
            if values.get('eof-reached'):
                self.status.set('播放完毕 · 可切换下一集')
                self.position = self.duration
            if time.monotonic() - self.last_save >= 5:
                self.save_progress()
            self._render_ai_subtitle_frame()
            if (self.ai_sub_mode != 'off' and not self.ai_sub_complete
                    and self.ai_sub_status in ('starting', 'running')
                    and self.current and time.monotonic() - self._last_sub_hb >= 3.5):
                self._last_sub_hb = time.monotonic()
                if hasattr(self.app, 'subtitle_heartbeat'):
                    self.app.subtitle_heartbeat(self.current['id'], self.position)
        if self.full:
            self.update_fullscreen_dock()
        delay = 100 if (self.ai_sub_mode != 'off' and self.ai_sub_cues) else 150
        self.job = self.after(delay, self.tick)

    def save_progress(self, *, force=False):
        if self.current and self.ready and self.duration > 0:
            state_key = (self.current['id'], round(float(self.position), 1), round(float(self.duration), 1))
            if force or state_key != self._last_saved_state:
                self.app.store.save_playback(self.current, self.position, self.duration)
                self._last_saved_state = state_key
        self.last_save = time.monotonic()

    def toggle_pause(self):
        if self.engine.values.get('eof-reached'):
            self.send('seek', 0, 'absolute+exact')
            self.send('set', 'pause', 'no')
        else:
            self.send('cycle', 'pause')

    def space(self, event):
        if isinstance(event.widget, (tk.Text, ttk.Entry, ttk.Combobox)):
            return
        self.toggle_pause()
        return 'break'

    def seek_to(self, seconds):
        if self.ready:
            target = max(0.0, float(seconds))
            if self.duration > 0:
                target = min(target, self.duration)
            self.send('seek', target, 'absolute+exact')
            self.send('set', 'pause', 'no')
            self._notify_ai_subtitle_seek(target)

    def seek_relative(self, seconds):
        if self.ready:
            self.send('seek', seconds, 'relative+exact')
            self._notify_ai_subtitle_seek(max(0.0, self.position + float(seconds)))
        return 'break'

    def seek_key(self, event, seconds):
        if isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox, ttk.Scale, ttk.Treeview)):
            return
        return self.seek_relative(seconds)

    def volume_key(self, event, delta):
        if isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox, ttk.Treeview)):
            return
        vol = max(0.0, min(100.0, float(self.volume.get()) + delta))
        self.volume.set(vol)
        self.on_volume_change(vol)
        self.status.set(f'音量 {int(round(vol))}%')
        return 'break'

    def fullscreen_key(self, event):
        if isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox)):
            return
        self.toggle_fullscreen()
        return 'break'

    def mute_key(self, event):
        if isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox)):
            return
        self.toggle_mute()
        return 'break'

    def milk_key(self, event):
        if isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox)):
            return
        self.record_milk()
        return 'break'

    def loop_key(self, event, action):
        if isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox)):
            return
        if not hasattr(self, 'loop_bar'):
            return
        if action in ('a', 'b'):
            self.loop_bar.set_point(action)
        elif action == 'toggle':
            self.loop_bar.toggle()
        elif action == 'clear':
            self.loop_bar.clear()
        return 'break'

    def _on_seek_start(self, value):
        if self.ready and self.duration > 0:
            self.dragging = True
            self._on_seek_change(value)

    def _on_seek_change(self, value):
        if self.dragging and self.duration > 0:
            target = max(0.0, min(self.duration, float(value)))
            self.progress.set(target)
            self.time_var.set(clock_text(target) + ' / ' + clock_text(self.duration))

    def _on_seek_commit(self, value):
        if self.dragging and self.ready and self.duration > 0:
            target = max(0.0, min(self.duration, float(value)))
            self.progress.set(target)
            self.dragging = False
            self.send('seek', target, 'absolute+exact')
            self._notify_ai_subtitle_seek(target)
        else:
            self.dragging = False

    def save_cover(self):
        if not self.ready or not self.engine.values.get('pause'):
            return
        snapshot = dict(self.current)
        temp_dir = Path(tempfile.mkdtemp(prefix='xueji-cover-'))
        frame = temp_dir / 'frame.png'
        try:
            self.engine.screenshot(frame)
        except (OSError, RuntimeError) as exc:
            shutil.rmtree(temp_dir, ignore_errors=True)
            self.status.set('封面保存失败：' + str(exc))
            return
        self.cover_button.configure(state='disabled')
        self.status.set('正在生成封面…')

        def worker():
            try:
                image = extract_frame(frame, still=True)
                err = None
            except Exception as exc:
                image, err = None, exc
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)

            def finish():
                if self.closed:
                    return
                if err is not None:
                    self.status.set('封面保存失败：' + str(err))
                    return
                try:
                    if not self.app.store.set_thumbnail(snapshot, image):
                        raise ValueError('视频存档已变化，请重新打开视频。')
                except (OSError, RuntimeError, ValueError) as exc:
                    self.status.set('封面保存失败：' + str(exc))
                    return
                self.app.refresh_all(clear_images=True)
                self.track_images.pop(str(snapshot['id']), None)
                self.schedule_track_images()
                self.status.set('当前画面已设为封面')
                self._notify_app('cover', snapshot['id'])

            if not self.closed:
                try:
                    self.after(0, finish)
                except tk.TclError:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def adjacent(self, offset):
        if not self.current:
            return
        index = next((i for i, row in enumerate(self.playlist) if row['id'] == self.current['id']), -1) + offset
        if 0 <= index < len(self.playlist):
            self.load(self.playlist[index]['id'])

    def play_selected(self, event=None):
        if event is not None and event.type == tk.EventType.ButtonPress:
            item = self.track_tree.identify_row(event.y)
        else:
            selected = self.track_tree.selection()
            item = selected[0] if selected else None
        if item:
            self.load(int(item))
        return 'break'

    def _popup_button_menu(self, button, menu):
        x = button.winfo_rootx()
        y = button.winfo_rooty() - 4
        menu.tk_popup(x, y)

    def _ai_sub_config(self):
        return merge_subtitle_config(load_prefs(self.app.store.path).get('subtitles'))

    def _load_cached_ai_subtitles(self, video_id):
        """Passively load an already-complete local subtitle cache without invoking any AI model."""
        cfg = self._ai_sub_config()
        self.ai_sub_lang = cfg['source_lang']
        cached = self.app.store.subtitle_cache_any(video_id, target_lang=cfg['target_lang'])
        if cached and cached.get('complete') and cached.get('cues'):
            self.ai_sub_cues = list(cached['cues'])
            self.ai_sub_complete = True
            self.ai_sub_status = 'ready'
            if cfg['enabled'] and cfg['display_mode'] != 'off':
                self.ai_sub_mode = cfg['display_mode']
            else:
                self.ai_sub_mode = 'off'
        else:
            self.ai_sub_cues = []
            self.ai_sub_complete = False
            self.ai_sub_status = 'idle'
            self.ai_sub_mode = 'off'
        self._last_overlay_ass = ''

    def _stop_ai_subtitles(self, *, clear_overlay=True):
        was_active = self.ai_sub_status in ('starting', 'running')
        self.ai_sub_mode = 'off'
        self.ai_sub_status = 'ready' if self.ai_sub_complete else 'idle'
        if clear_overlay and self.engine and self._last_overlay_ass:
            try:
                self.engine.remove_osd_overlay(1)
            except RuntimeError:
                pass
            self._last_overlay_ass = ''
        if was_active and hasattr(self.app, 'subtitle_stop'):
            self.app.subtitle_stop()

    def _notify_ai_subtitle_seek(self, target_pos):
        if (self.current and self.ai_sub_mode != 'off'
                and not self.ai_sub_complete and self.ai_sub_status in ('starting', 'running')):
            if hasattr(self.app, 'subtitle_seek'):
                self.app.subtitle_seek(self.current['id'], target_pos)
            self._last_sub_hb = time.monotonic()

    def _render_ai_subtitle_frame(self):
        if not self.engine or self.closed:
            return
        if self.ai_sub_mode == 'off' or not self.ai_sub_cues:
            if self._last_overlay_ass:
                try:
                    self.engine.remove_osd_overlay(1)
                except RuntimeError:
                    pass
                self._last_overlay_ass = ''
            return
        cue = find_cue_at(self.ai_sub_cues, self.position)
        cfg = self._ai_sub_config()
        ass = format_ass_overlay(cue, mode=self.ai_sub_mode, style=cfg.get('style'))
        if ass == self._last_overlay_ass:
            return
        try:
            if ass:
                self.engine.set_osd_overlay(1, ass)
            else:
                self.engine.remove_osd_overlay(1)
            self._last_overlay_ass = ass
        except RuntimeError:
            pass

    def set_ai_subtitle_mode(self, mode, *, source_lang=None):
        if mode not in DISPLAY_MODES:
            return
        if source_lang is not None:
            self.ai_sub_lang = source_lang
        if mode == 'off':
            self._stop_ai_subtitles(clear_overlay=True)
            self.status.set('已关闭 AI 实时字幕')
            return
        if not self.current:
            return
        self.ai_sub_mode = mode
        mode_labels = {'bilingual': '双语', 'translated': '仅中文', 'original': '仅原文'}
        # Already complete in cache -> display immediately with 0 inference
        if self.ai_sub_complete and self.ai_sub_cues and source_lang is None:
            self._render_ai_subtitle_frame()
            self.status.set(f'AI 字幕已加载缓存（{mode_labels.get(mode, mode)}）')
            return
        if hasattr(self.app, 'subtitle_start'):
            self.ai_sub_status = 'starting'
            self._last_sub_hb = time.monotonic()
            self.app.subtitle_start(self.current['id'], self.position, mode, self.ai_sub_lang)
            self.status.set(f'正在启动 AI 实时字幕（{mode_labels.get(mode, mode)}）…')
        else:
            self.status.set('当前模式暂不支持 AI 实时字幕')

    def on_subtitle_event(self, msg):
        if self.closed or not isinstance(msg, dict) or not self.current:
            return
        if int(msg.get('video_id') or 0) != int(self.current['id']):
            return
        cues = msg.get('cues')
        if isinstance(cues, list):
            self.ai_sub_cues = cues
        self.ai_sub_complete = bool(msg.get('complete', self.ai_sub_complete))
        st = str(msg.get('status') or '')
        if st:
            self.ai_sub_status = st
        if st == 'error':
            self.ai_sub_mode = 'off'
            self._render_ai_subtitle_frame()
            self.status.set('AI 字幕：' + str(msg.get('message') or '启动失败'))
            return
        if st == 'ready' and self.ai_sub_mode != 'off':
            self.status.set(f'AI 字幕就绪（共 {len(self.ai_sub_cues)} 句）')
        elif st == 'running' and self.ai_sub_mode != 'off' and self.ai_sub_cues:
            ahead = max(0.0, self.ai_sub_cues[-1]['e'] - self.position)
            self.status.set(f'AI 实时字幕 · 已缓冲 +{int(round(ahead))}s')
        self._render_ai_subtitle_frame()

    def show_subtitle_menu(self):
        menu = tk.Menu(self, **self._menu_opts)
        ai_modes = [
            ('off', '关闭 AI 实时字幕'),
            ('bilingual', '✨ AI 双语字幕（中 + 原文）'),
            ('translated', '✨ AI 仅中文字幕'),
            ('original', '✨ AI 仅原文字幕'),
        ]
        for key, label in ai_modes:
            mark = '✓ ' if self.ai_sub_mode == key else '   '
            menu.add_command(label=mark + label, command=lambda m=key: self.set_ai_subtitle_mode(m))
        lang_menu = tk.Menu(menu, **self._menu_opts)
        for code, lbl in (('auto', '自动检测'), ('en', '英语 (en)'), ('ja', '日语 (ja)'), ('ko', '韩语 (ko)'), ('zh', '中文 (zh)')):
            mark = '✓ ' if self.ai_sub_lang == code else '   '
            lang_menu.add_command(
                label=mark + lbl,
                command=lambda c=code: self.set_ai_subtitle_mode(
                    self.ai_sub_mode if self.ai_sub_mode != 'off' else 'bilingual', source_lang=c
                ),
            )
        menu.add_cascade(label='   AI 源语种', menu=lang_menu)
        menu.add_separator()
        tracks = [t for t in (self.engine.track_list() if self.engine else []) if t.get('type') == 'sub']
        any_sel = any(t.get('selected') for t in tracks)
        menu.add_command(
            label=('✓ ' if not any_sel else '   ') + '关闭视频内嵌字幕',
            command=lambda: (self.send('set', 'sid', 'no'), self.status.set('已关闭视频内嵌字幕')),
        )
        if tracks:
            menu.add_separator()
            for tr in tracks:
                tid = tr.get('id')
                parts = [f'字幕 #{tid}']
                if tr.get('lang'):
                    parts.append(str(tr['lang']))
                if tr.get('title'):
                    parts.append(str(tr['title']))
                mark = '✓ ' if tr.get('selected') else '   '
                menu.add_command(
                    label=mark + ' · '.join(parts),
                    command=lambda i=tid, lbl=' · '.join(parts): (self.send('set', 'sid', str(i)), self.status.set(f'已切换 {lbl}')),
                )
        menu.add_separator()
        menu.add_command(label='加载外挂字幕文件…', command=self.subtitle)
        self._popup_button_menu(self.sub_btn, menu)

    def show_audio_menu(self):
        menu = tk.Menu(self, **self._menu_opts)
        tracks = [t for t in (self.engine.track_list() if self.engine else []) if t.get('type') == 'audio']
        if not tracks:
            menu.add_command(label='（无可选音轨）', state='disabled')
        else:
            for tr in tracks:
                tid = tr.get('id')
                parts = [f'音轨 #{tid}']
                if tr.get('lang'):
                    parts.append(str(tr['lang']))
                if tr.get('title'):
                    parts.append(str(tr['title']))
                if tr.get('codec'):
                    parts.append(str(tr['codec']))
                mark = '✓ ' if tr.get('selected') else '   '
                menu.add_command(
                    label=mark + ' · '.join(parts),
                    command=lambda i=tid, lbl=' · '.join(parts): (self.send('set', 'aid', str(i)), self.status.set(f'已切换 {lbl}')),
                )
        self._popup_button_menu(self.audio_btn, menu)

    def subtitle(self):
        path = filedialog.askopenfilename(
            parent=self, title='选择字幕（只读）',
            filetypes=[('字幕', '*.srt *.ass *.ssa *.vtt'), ('所有文件', '*.*')],
        )
        if path:
            self.send('sub-add', path, 'select')

    def update_fullscreen_dock(self):
        try:
            px = self.winfo_pointerx()
            py = self.winfo_pointery()
            left_x = self.winfo_rootx()
            right_x = left_x + self.winfo_width()
            bottom = self.winfo_rooty() + self.winfo_height()
            near_bottom = (left_x <= px <= right_x) and (0 <= bottom - py <= 120)
        except tk.TclError:
            near_bottom = False
        now = time.monotonic()
        if near_bottom or self.dragging:
            self.full_dock_until = now + 2.2
            if not self.full_dock_shown:
                self.dock.place(relx=0.0, rely=1.0, relwidth=1.0, anchor='sw')
                self.dock.lift()
                self.full_dock_shown = True
        elif self.full_dock_shown and now >= self.full_dock_until:
            self.dock.place_forget()
            self.full_dock_shown = False

    def toggle_fullscreen(self):
        self.full = not self.full
        self.attributes('-fullscreen', self.full)
        if self.full:
            self.header.pack_forget()
            self.body.forget(self.side)
            self.body.pack_configure(padx=0, pady=0)
            self.dock.pack_forget()
            self.dock.place_forget()
            self.full_dock_shown = False
            self.full_btn.configure(text='退出全屏')
            self.configure(bg='#05070B')
        else:
            self.configure(bg=DARK_BG)
            self.body.pack_configure(padx=16, pady=(0, 14))
            self.header.pack(fill='x', before=self.body)
            self.body.add(self.side, weight=0)
            self.dock.place_forget()
            self.dock.pack(fill='x')
            self.full_dock_shown = True
            self.full_btn.configure(text='全屏')
        self.surface.focus_set()

    def close(self):
        if self.closed:
            return
        self._stop_ai_subtitles(clear_overlay=True)
        self.save_progress(force=True)
        if self.current:
            self._notify_app('playback', self.current['id'])
        prefs = getattr(self.app, 'prefs', None)
        if isinstance(prefs, dict):
            prefs['player_volume'] = round(float(self.volume.get()), 1)
            prefs['player_speed'] = self.speed.get()
            prefs['player_list_mode'] = self.list_mode.get()
            if not self.full:
                try:
                    prefs['player_geometry'] = self.geometry()
                except tk.TclError:
                    pass
            if hasattr(self.app, 'save_prefs'):
                self.app.save_prefs()
        self.closed = True
        if self.image_job is not None:
            self.after_cancel(self.image_job)
        if self.job:
            self.after_cancel(self.job)
        if self.engine:
            try:
                self.engine.command('stop')
            except RuntimeError:
                pass
            thread = self.engine.close()
            if thread:
                deadline = time.monotonic() + 1.5
                while thread.is_alive() and time.monotonic() < deadline:
                    try:
                        self.update_idletasks()
                    except tk.TclError:
                        break
                    thread.join(0.02)
        self.destroy()
        if getattr(self.app, 'player', None) is self:
            self.app.player = None
