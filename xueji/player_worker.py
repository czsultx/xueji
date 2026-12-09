"""Dedicated child-process host for the Dark Cinema libmpv Player (avoids WinForms/Tk thread clashes)."""
import base64
from collections import OrderedDict
import json
from pathlib import Path
import sys
import threading
import tkinter as tk
from tkinter import ttk

from .dialogs import IntegerDialog
from .player import Player
from .prefs import load_prefs, record_recent_played, save_prefs
from .store import Store

_MAX_IMAGE_CACHE = 200


class _WorkerApp:
    """Minimal Application adapter used when Player runs inside the IPC worker process."""

    def __init__(self, root, store, emit):
        self.root = root
        self.store = store
        self._emit = emit
        self.player = None
        self.prefs = load_prefs(self.store.path)
        self._images = OrderedDict()
        self.placeholder = tk.PhotoImage(width=86, height=48)
        self.placeholder.put('#1D2534', to=(0, 0, 86, 48))

    def save_prefs(self):
        updates = {}
        for key in ('player_volume', 'player_speed', 'player_list_mode', 'player_geometry'):
            if key in self.prefs:
                updates[key] = self.prefs[key]
        if updates:
            save_prefs(self.store, updates)

    def flush_editor(self):
        pass

    def notify_change(self, kind, video_id=None):
        self._emit({'event': 'changed', 'kind': kind, 'video_id': video_id})

    def subtitle_start(self, video_id, position, mode, source_lang):
        self._emit({
            'event': 'sub_cmd', 'action': 'start',
            'video_id': int(video_id), 'position': float(position),
            'mode': str(mode), 'source_lang': str(source_lang or 'auto'),
        })

    def subtitle_seek(self, video_id, position):
        self._emit({
            'event': 'sub_cmd', 'action': 'seek',
            'video_id': int(video_id), 'position': float(position),
        })

    def subtitle_heartbeat(self, video_id, position):
        self._emit({
            'event': 'sub_cmd', 'action': 'heartbeat',
            'video_id': int(video_id), 'position': float(position),
        })

    def subtitle_stop(self):
        self._emit({'event': 'sub_cmd', 'action': 'stop'})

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
        record_recent_played(self.store, video_id)

    def cached_image(self, video_id):
        if video_id in self._images:
            self._images.move_to_end(video_id)
            return self._images[video_id]
        raw = self.store.thumbnail(video_id)
        if not raw:
            val = None
        else:
            try:
                full = tk.PhotoImage(data=base64.b64encode(raw).decode('ascii'))
                small = full.subsample(3, 3)
                val = (full, small)
            except tk.TclError:
                val = None
        self._images[video_id] = val
        self._images.move_to_end(video_id)
        while len(self._images) > _MAX_IMAGE_CACHE:
            self._images.popitem(last=False)
        return val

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
    store_closed = {'done': False}

    def close_store_once():
        if not store_closed['done']:
            store_closed['done'] = True
            try:
                store.close(checkpoint=False)
            except Exception:
                pass

    def handle_cmd(msg):
        if not isinstance(msg, dict):
            return
        cmd = msg.get('cmd')
        if cmd == 'quit':
            if app.player and app.player.winfo_exists():
                app.player.close()
            emit({'event': 'closed'})
            close_store_once()
            root.quit()
            return
        if cmd == 'close':
            if app.player and app.player.winfo_exists():
                app.player.close()
            emit({'event': 'closed'})
            return
        if cmd in ('sub_reset', 'sub_append'):
            if app.player and app.player.winfo_exists():
                app.player.on_subtitle_event(msg)
            return
        if cmd == 'play':
            try:
                vid = int(msg['video_id'])
                start_at = msg.get('start_at')
                if start_at is not None:
                    start_at = float(start_at)
                playlist_ids = msg.get('playlist_ids')
                if app.player and app.player.winfo_exists():
                    app.player.load(vid, start_at=start_at, playlist_ids=playlist_ids)
                    app.player.deiconify()
                    app.player.lift()
                    app.player.focus_force()
                else:
                    app.player = Player(app, vid, start_at=start_at, playlist_ids=playlist_ids)
                    if icon.exists():
                        try:
                            app.player.iconbitmap(str(icon))
                        except tk.TclError:
                            pass
                    app.player.lift()
                    app.player.focus_force()
            except Exception as exc:
                emit({'event': 'error', 'message': str(exc)})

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
        if app.player and app.player.winfo_exists():
            try:
                app.player.close()
            except Exception:
                pass
        close_store_once()
        try:
            root.destroy()
        except tk.TclError:
            pass
    return 0
