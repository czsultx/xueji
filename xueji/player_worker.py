"""Dedicated child-process host for the Dark Cinema libmpv Player (avoids WinForms/Tk thread clashes)."""
import base64
import json
from pathlib import Path
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from .dialogs import IntegerDialog
from .player import Player
from .store import Store


class _WorkerApp:
    """Minimal Application adapter used when Player runs inside the IPC worker process."""
    def __init__(self, root, store, emit):
        self.root = root
        self.store = store
        self._emit = emit
        self.player = None
        self.prefs = self._load_prefs()
        self._images = {}
        self.placeholder = tk.PhotoImage(width=86, height=48)
        self.placeholder.put('#1D2534', to=(0, 0, 86, 48))

    def _prefs_path(self):
        return self.store.path.parent / 'ui-prefs.json'

    def _load_prefs(self):
        try:
            data = json.loads(self._prefs_path().read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_prefs(self):
        path = self._prefs_path()
        try:
            if self.store.is_source_location(path):
                return
            current = self._load_prefs()
            for key in ('player_volume', 'player_speed', 'player_list_mode', 'player_geometry'):
                if key in self.prefs:
                    current[key] = self.prefs[key]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding='utf-8')
        except OSError:
            pass

    def flush_editor(self):
        pass

    def notify_change(self, kind, video_id=None):
        self._emit({'event': 'changed', 'kind': kind, 'video_id': video_id})

    def refresh_all(self, *, clear_images=False):
        if clear_images:
            self._images.clear()
        if self.player and self.player.winfo_exists():
            self.player.sync_like()

    def refresh_videos(self):
        pass

    def refresh_milk_views(self):
        pass

    def record_video_open(self, video_id):
        self.store.record_video_open(video_id)
        path = self._prefs_path()
        try:
            if not self.store.is_source_location(path):
                current = self._load_prefs()
                recent = [int(x) for x in current.get('recent_played', []) if isinstance(x, int) or (isinstance(x, str) and x.isdigit())]
                vid = int(video_id)
                current['recent_played'] = [vid] + [x for x in recent if x != vid][:99]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding='utf-8')
        except OSError:
            pass

    def cached_image(self, video_id):
        if video_id in self._images:
            return self._images[video_id]
        raw = self.store.thumbnail(video_id)
        if not raw:
            self._images[video_id] = None
            return None
        try:
            full = tk.PhotoImage(data=base64.b64encode(raw).decode('ascii'))
            small = full.subsample(3, 3)
            self._images[video_id] = (full, small)
            return self._images[video_id]
        except tk.TclError:
            self._images[video_id] = None
            return None

    def add_like_count_menu(self, menu, *, vid=None, folder=None, player=None):
        def set_count(value=None):
            video_id = player.current['id'] if player and vid is None else vid
            if value is None:
                current = self.store.is_favorite(video_id)
                owner = player if (player and player.winfo_exists()) else self.root
                value = IntegerDialog(
                    owner, '自定义喜欢次数', '喜欢次数（0 表示不喜欢）',
                    initial=current, minvalue=0, maxvalue=2**63 - 1, dark=True,
                ).result
                if value is None:
                    return
            if player and (player.before_like is None or getattr(player, 'before_like_video', None) != video_id):
                player.remember_before_like(video_id)
                player.before_like_video = video_id
            self.store.set_like_count(value, vid=video_id)
            self.refresh_all()
            self.notify_change('like', video_id)

        menu.add_command(label='喜欢设为 1 次', command=lambda: set_count(1))
        menu.add_command(label='自定义喜欢次数…', command=set_count)


def run_worker(db_path):
    """Run stdin/stdout JSON-line IPC loop driving a single dark-cinema Player window."""
    write_lock = threading.Lock()

    def emit(payload):
        try:
            line = json.dumps(payload, ensure_ascii=False) + '\n'
            with write_lock:
                sys.stdout.write(line)
                sys.stdout.flush()
        except OSError:
            pass

    root = tk.Tk()
    root.withdraw()
    try:
        root.tk.call('tk', 'scaling', 4 / 3)
        style = ttk.Style(root)
        style.theme_use('clam')
        # Match light styling for modal dialogs spawned from player (MilkDialog/TagDialog/NotesDialog).
        style.configure('.', font=('Microsoft YaHei UI', 10), background='#F6F7FB', foreground='#111827')
        style.configure('TFrame', background='#F6F7FB')
        style.configure('TLabel', background='#F6F7FB', foreground='#111827')
        style.configure('Muted.TLabel', foreground='#6B7280')
        style.configure('Heading.TLabel', font=('Microsoft YaHei UI', 13, 'bold'))
        style.configure('TButton', background='white', borderwidth=0, padding=(12, 8))
        style.configure('Primary.TButton', background='#4F63E7', foreground='white', padding=(12, 8))
        style.map('Primary.TButton', background=[('active', '#3E52D8')])
        style.configure('TEntry', padding=7, fieldbackground='white')
    except tk.TclError:
        pass

    icon = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets' / 'app.ico'
    store = Store(Path(db_path), initialize_schema=False)
    app = _WorkerApp(root, store, emit)

    def handle_cmd(msg):
        cmd = msg.get('cmd')
        if cmd == 'quit':
            if app.player and app.player.winfo_exists():
                app.player.close()
            store.close(checkpoint=False)
            root.quit()
            return
        if cmd == 'close':
            if app.player and app.player.winfo_exists():
                app.player.close()
            return
        if cmd == 'play':
            vid = int(msg['video_id'])
            start_at = msg.get('start_at')
            if start_at is not None:
                start_at = float(start_at)
            try:
                if app.player and app.player.winfo_exists():
                    app.player.load(vid, start_at=start_at)
                    app.player.deiconify()
                    app.player.lift()
                    app.player.focus_force()
                else:
                    app.player = Player(app, vid, start_at=start_at)
                    if icon.exists():
                        try:
                            app.player.iconbitmap(str(icon))
                        except tk.TclError:
                            pass
                    app.player.lift()
                    app.player.focus_force()
            except Exception as exc:
                emit({'event': 'error', 'message': str(exc)})
                try:
                    messagebox.showerror('播放器未能启动', str(exc), parent=root)
                except tk.TclError:
                    pass

    def reader():
        try:
            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                try:
                    root.after(0, handle_cmd, msg)
                except tk.TclError:
                    break
        finally:
            try:
                root.after(0, handle_cmd, {'cmd': 'quit'})
            except tk.TclError:
                pass

    threading.Thread(target=reader, daemon=True).start()
    emit({'event': 'ready'})
    try:
        root.mainloop()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
    return 0
