"""Modern WebView2 desktop shell backend, native dialog bridge, and libmpv IPC controller."""
from contextlib import closing
import ctypes
from datetime import datetime
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from . import __version__
from .duplicates import Candidate, candidates as find_duplicates
from .favorites import favorite_nodes
from .file_ops import copy_paths, paste_files
from .paths import normalize_relative, resolve_video
from .recycle import remove_candidate
from .scanner import ScanCancelled, VIDEO_EXTENSIONS, scan
from .store import STATES, Store
from .thumbnails import ThumbnailCancelled, extract_frame


def _ui_dir():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    return base / 'xueji' / 'desktop_ui'


def _prefs_path(db_path):
    return Path(db_path).parent / 'ui-prefs.json'


def _load_prefs(db_path):
    try:
        data = json.loads(_prefs_path(db_path).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_prefs(store, updates):
    path = _prefs_path(store.path)
    if store.is_source_location(path):
        return {}
    current = _load_prefs(store.path)
    if isinstance(updates, dict):
        current.update(updates)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding='utf-8')
    except OSError:
        pass
    return current


class PlayerClient:
    """Manages a persistent child-process Dark Cinema libmpv player over JSON-line stdin/stdout."""
    def __init__(self, db_path, on_event=None):
        self.db_path = Path(db_path)
        self.on_event = on_event
        self._lock = threading.Lock()
        self._proc = None

    def _spawn_args(self):
        if getattr(sys, 'frozen', False):
            return [sys.executable, '--player-worker', '--db', str(self.db_path)]
        entry = Path(__file__).resolve().parents[1] / 'main.py'
        return [sys.executable, str(entry), '--player-worker', '--db', str(self.db_path)]

    def _ensure_started(self):
        if self._proc is not None and self._proc.poll() is None:
            return
        env = os.environ.copy()
        kwargs = {
            'stdin': subprocess.PIPE,
            'stdout': subprocess.PIPE,
            'stderr': subprocess.DEVNULL,
            'text': True,
            'encoding': 'utf-8',
            'bufsize': 1,
            'env': env,
        }
        if os.name == 'nt':
            kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        proc = subprocess.Popen(self._spawn_args(), **kwargs)
        self._proc = proc
        threading.Thread(target=self._read_events, args=(proc,), daemon=True).start()

    def _read_events(self, proc):
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if self.on_event:
                    try:
                        self.on_event(event)
                    except Exception:
                        pass
        except OSError:
            pass

    def _send(self, payload):
        with self._lock:
            self._ensure_started()
            try:
                self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
                self._proc.stdin.flush()
            except OSError:
                self._proc = None
                self._ensure_started()
                self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
                self._proc.stdin.flush()

    def play(self, video_id, start_at=None):
        self._send({'cmd': 'play', 'video_id': int(video_id), 'start_at': start_at})

    def close_window(self):
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._proc.stdin.write(json.dumps({'cmd': 'close'}) + '\n')
                    self._proc.stdin.flush()
                except OSError:
                    pass

    def shutdown(self):
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.stdin.write(json.dumps({'cmd': 'quit'}) + '\n')
                proc.stdin.flush()
            except OSError:
                pass
            try:
                proc.wait(timeout=2.5)
            except subprocess.TimeoutExpired:
                proc.terminate()


def _coerce_recorded_at(raw):
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    s = s.replace(' ', 'T')
    if len(s) == 16 and s[10] == 'T':
        s += ':00'
    return s


def _record_recent_played(store, vid):
    current = _load_prefs(store.path)
    recent = [int(x) for x in current.get('recent_played', []) if isinstance(x, int) or (isinstance(x, str) and x.isdigit())]
    vid = int(vid)
    recent = [vid] + [x for x in recent if x != vid][:99]
    _save_prefs(store, {'recent_played': recent})


def _apply_webview_titlebar(window, dark):
    """Synchronize Windows 10/11 native titlebar color with WebView2 light/dark theme."""
    if os.name != 'nt' or window is None:
        return False
    try:
        hwnd = 0
        native = getattr(window, 'native', None)
        if native is not None:
            handle = getattr(native, 'Handle', None)
            if handle is not None:
                hwnd = int(handle.ToInt64()) if hasattr(handle, 'ToInt64') else int(handle)
        if not hwnd:
            title = getattr(window, 'title', '') or ''
            if title:
                hwnd = int(ctypes.windll.user32.FindWindowW(None, title))
        if not hwnd:
            return False
        val = ctypes.c_int(1 if dark else 0)
        dwm = ctypes.windll.dwmapi
        applied = False
        for attr in (20, 19):
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                applied = True
                break
        if applied:
            # Force Windows to repaint the non-client titlebar immediately without flashing.
            SWP_NOSIZE = 0x0001
            SWP_NOMOVE = 0x0002
            SWP_NOZORDER = 0x0004
            SWP_FRAMECHANGED = 0x0020
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
        return applied
    except Exception:
        return False


def _import_share_module():
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    mobile_dir = root / 'mobile'
    if mobile_dir.is_dir() and str(mobile_dir) not in sys.path:
        sys.path.insert(0, str(mobile_dir))
    import share
    return share


class EmbeddedShareManager:
    """Manages an embedded LAN companion HTTP server + UDP discovery beacon bound to the active catalog DB."""
    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._server = None
        self._thread = None
        self._qr_svg = ''

    def _status_unlocked(self):
        share_mod = _import_share_module()
        ips = share_mod.discover_lan_ips()
        prefs = _load_prefs(self.db_path)
        pref_port = int(prefs.get('share_preferred_port', share_mod.DEFAULT_SHARE_PORT) or share_mod.DEFAULT_SHARE_PORT)
        saved_host = prefs.get('share_host', '')
        default_host = saved_host if saved_host in ips else (ips[0] if ips else '')
        srv = self._server
        if srv is None:
            return {
                'running': False,
                'ips': ips,
                'host': default_host,
                'port': pref_port,
                'preferred_port': pref_port,
                'pin': '',
                'allow_file_ops': bool(prefs.get('share_allow_file_ops', False)),
                'url': '',
                'connect_uri': '',
                'qr_svg': '',
                'db_path': str(self.db_path),
                'discovery_port': share_mod.DISCOVERY_PORT,
                'hostname': socket.gethostname() or '学迹电脑',
            }
        host, port = srv.server_address
        address = f'{host}:{port}'
        connect_uri = f'xueji://connect?addr={address}&pin={srv.pin}'
        return {
            'running': True,
            'ips': ips,
            'host': host,
            'port': port,
            'preferred_port': pref_port,
            'pin': srv.pin,
            'allow_file_ops': bool(srv.allow_file_ops),
            'url': f'http://{address}/',
            'address': address,
            'connect_uri': connect_uri,
            'qr_svg': self._qr_svg,
            'db_path': str(self.db_path),
            'discovery_port': share_mod.DISCOVERY_PORT,
            'hostname': socket.gethostname() or '学迹电脑',
        }

    def status(self):
        with self._lock:
            return self._status_unlocked()

    def start(self, *, host=None, preferred_port=None, allow_file_ops=None, enable_discovery=True):
        with self._lock:
            share_mod = _import_share_module()
            if self._server is not None:
                return self._status_unlocked()
            ips = share_mod.discover_lan_ips()
            prefs = _load_prefs(self.db_path)
            chosen_host = (host or '').strip() or (prefs.get('share_host') if prefs.get('share_host') in ips else (ips[0] if ips else ''))
            if not chosen_host:
                raise ValueError('未检测到可用的局域网 IP 地址，请先将电脑连接到 Wi-Fi 或路由器。')
            if preferred_port is None:
                pref_port = int(prefs.get('share_preferred_port', share_mod.DEFAULT_SHARE_PORT) or share_mod.DEFAULT_SHARE_PORT)
            else:
                pref_port = int(preferred_port)
                if not 0 <= pref_port <= 65535:
                    raise ValueError('端口号必须在 0 到 65535 之间（0 表示自动随机端口）。')
            allow = bool(prefs.get('share_allow_file_ops', False)) if allow_file_ops is None else bool(allow_file_ops)
            srv = share_mod.create_server_preferred(
                chosen_host, self.db_path,
                preferred_port=pref_port,
                allow_file_ops=allow,
                enable_discovery=enable_discovery,
            )
            self._server = srv
            actual_host, actual_port = srv.server_address
            connect_uri = f'xueji://connect?addr={actual_host}:{actual_port}&pin={srv.pin}'
            self._qr_svg = share_mod.make_qr_svg(connect_uri)
            self._thread = threading.Thread(target=srv.serve_forever, daemon=True)
            self._thread.start()
            store = Store(self.db_path, initialize_schema=False)
            try:
                _save_prefs(store, {
                    'share_host': chosen_host,
                    'share_preferred_port': pref_port,
                    'share_allow_file_ops': allow,
                })
            finally:
                store.close(checkpoint=False)
            return self._status_unlocked()

    def stop(self):
        with self._lock:
            srv, self._server = self._server, None
            self._thread = None
            self._qr_svg = ''
            if srv is not None:
                share_mod = _import_share_module()
                share_mod.stop_server_instance(srv)
            return self._status_unlocked()

    def set_file_ops(self, allow):
        with self._lock:
            allow = bool(allow)
            if self._server is not None:
                self._server.allow_file_ops = allow
            store = Store(self.db_path, initialize_schema=False)
            try:
                _save_prefs(store, {'share_allow_file_ops': allow})
            finally:
                store.close(checkpoint=False)
            return self._status_unlocked()

    def regenerate_pin(self):
        with self._lock:
            if self._server is None:
                raise ValueError('局域网共享尚未开启。')
            share_mod = _import_share_module()
            self._server.pin = f'{secrets.randbelow(10**8):08}'
            self._server.token = secrets.token_hex(32)
            host, port = self._server.server_address
            self._qr_svg = share_mod.make_qr_svg(f'xueji://connect?addr={host}:{port}&pin={self._server.pin}')
            return self._status_unlocked()


class DesktopController:
    """Stateless-per-request catalog API + background scan/thumbnail tasks for the desktop WebView2 UI."""
    def __init__(self, db_path, *, on_push=None):
        self.db_path = Path(db_path)
        self.on_push = on_push
        self.lock = threading.Lock()
        self.player = PlayerClient(self.db_path, on_event=self._on_player_event)
        self.share_manager = EmbeddedShareManager(self.db_path)
        self._scan_lock = threading.Lock()
        self._scan_state = {'running': False}
        self._scan_cancel = threading.Event()
        self._thumb_lock = threading.Lock()
        self._thumb_state = {'running': False}
        self._thumb_cancel = threading.Event()

    def _on_player_event(self, event):
        if self.on_push and event.get('event') in ('changed', 'error'):
            self.on_push(event)

    def _open_store(self):
        return Store(self.db_path, initialize_schema=False)

    def _milk_counts_map(self, store):
        year_str = str(datetime.now().year)
        rows = store.db.execute(
            '''SELECT video_id,
                      COALESCE(SUM(CASE WHEN substr(recorded_at,1,4)=? THEN 1 ELSE 0 END), 0),
                      COUNT(*)
               FROM milk_logs WHERE video_id IS NOT NULL GROUP BY video_id''',
            (year_str,),
        )
        return {vid: (yc, tc) for vid, yc, tc in rows}

    def _milk_daily_map(self, store, year):
        if year is not None:
            rows = store.db.execute(
                'SELECT substr(recorded_at,1,10), COUNT(*) FROM milk_logs WHERE substr(recorded_at,1,4)=? GROUP BY 1',
                (f'{int(year):04d}',),
            )
        else:
            rows = store.db.execute(
                'SELECT substr(recorded_at,1,10), COUNT(*) FROM milk_logs GROUP BY 1'
            )
        return {day: cnt for day, cnt in rows if day}

    def handle(self, op, p):
        if not isinstance(op, str):
            raise ValueError('请求操作无效。')
        p = p if isinstance(p, dict) else {}

        if op == 'scan_status':
            with self._scan_lock:
                return dict(self._scan_state)
        if op == 'scan_cancel':
            self._scan_cancel.set()
            return {'ok': True}
        if op == 'thumbs_status':
            with self._thumb_lock:
                return dict(self._thumb_state)
        if op == 'thumbs_cancel':
            self._thumb_cancel.set()
            return {'ok': True}
        if op == 'open_mobile_link':
            return self._open_mobile_link()
        if op == 'share_status':
            return self.share_manager.status()
        if op == 'share_start':
            return self.share_manager.start(
                host=p.get('host'),
                preferred_port=p.get('preferred_port'),
                allow_file_ops=p.get('allow_file_ops'),
            )
        if op == 'share_stop':
            return self.share_manager.stop()
        if op == 'share_set_file_ops':
            return self.share_manager.set_file_ops(bool(p.get('allow_file_ops')))
        if op == 'share_regenerate_pin':
            return self.share_manager.regenerate_pin()

        store = self._open_store()
        try:
            if op == 'bootstrap':
                return self._bootstrap(store)
            if op == 'list':
                return self._list(store, p)
            if op == 'video_detail':
                return self._video_detail(store, int(p['id']))
            if op == 'video_edit':
                vid = int(p['id'])
                store.edit_video(vid, p.get('tags', []), p.get('notes', ''), p.get('state', '未学'))
                return self._video_detail(store, vid)
            if op == 'batch_tags':
                ids = [int(x) for x in p.get('ids', [])]
                folders = [(int(f['source_id']), f['relative_path']) for f in p.get('folders', [])]
                tags = p.get('tags', [])
                if ids:
                    if p.get('replace'):
                        for vid in ids:
                            store.set_video_tags(vid, tags)
                    else:
                        store.add_tags(ids, tags)
                if folders:
                    store.tag_folders(folders, tags, replace=bool(p.get('replace')))
                return {'ok': True}
            if op == 'batch_state':
                store.set_state([int(x) for x in p.get('ids', [])], p['state'])
                return {'ok': True}
            if op == 'batch_favorite':
                ids = [int(x) for x in p.get('ids', [])]
                folders = [(int(f['source_id']), f['relative_path']) for f in p.get('folders', [])]
                if p.get('add', True):
                    store.add_like(ids, folders)
                else:
                    if folders:
                        store.mark_folders(folders, 'favorite', False)
                    if ids:
                        store.set_favorite(ids, False)
                return {'ok': True}
            if op == 'set_like_count':
                folder = None
                if p.get('folder'):
                    folder = (int(p['folder']['source_id']), p['folder']['relative_path'])
                vid = int(p['vid']) if p.get('vid') is not None else None
                store.set_like_count(int(p['value']), vid=vid, folder=folder)
                return {'ok': True}
            if op == 'folder_pin':
                store.mark_folders([(int(p['source_id']), p['folder'])], 'pinned', bool(p['value']))
                return {'ok': True}
            if op == 'folder_open':
                store.record_folder_open(int(p['source_id']), p['folder'])
                return {'ok': True}
            if op == 'video_remove_archive':
                ids = [int(x) for x in p.get('ids', [])]
                if ids:
                    self.player.close_window()
                    store.delete_videos(ids)
                return {'ok': True}
            if op == 'video_trash':
                ids = [int(x) for x in p.get('ids', [])]
                self.player.close_window()
                removed = 0
                for vid in ids:
                    v = store.video(vid)
                    cand = Candidate(
                        Path(v['root']) / v['relative_path'], v['size'],
                        v.get('width') or 0, v.get('height') or 0, 0, vid, v['modified'],
                    )
                    remove_candidate(store, cand, True)
                    removed += 1
                return {'removed': removed}
            if op == 'source_add':
                sid = store.add_source(p['name'], p['root'])
                if p.get('scan'):
                    self._start_scan(sid)
                return {'id': sid}
            if op == 'source_edit':
                store.update_source(int(p['source_id']), p['name'], p['root'])
                return {'ok': True}
            if op == 'source_delete':
                self.player.close_window()
                store.delete_source(int(p['source_id']))
                return {'ok': True}
            if op == 'scan_start':
                self._start_scan(int(p['source_id']))
                return {'ok': True}
            if op == 'thumbs_start':
                sid = int(p['source_id']) if p.get('source_id') is not None else None
                vids = [int(x) for x in p['video_ids']] if p.get('video_ids') is not None else None
                self._start_thumbs(source_id=sid, video_ids=vids, force=bool(p.get('force')))
                return {'ok': True}
            if op == 'collection_new':
                cid = store.add_collection(p['name'])
                return {'id': cid}
            if op == 'collection_rename':
                store.rename_collection(int(p['collection_id']), p['name'])
                return {'ok': True}
            if op == 'collection_delete':
                store.delete_collection(int(p['collection_id']))
                return {'ok': True}
            if op == 'collection_add':
                store.add_to_collection(int(p['collection_id']), [int(x) for x in p.get('ids', [])])
                return {'ok': True}
            if op == 'collection_remove':
                store.remove_from_collection(int(p['collection_id']), [int(x) for x in p.get('ids', [])])
                return {'ok': True}
            if op == 'collection_move':
                store.move_in_collection(int(p['collection_id']), int(p['video_id']), int(p['direction']))
                return {'ok': True}
            if op == 'collection_reorder':
                store.reorder_collection(int(p['collection_id']), [int(x) for x in p.get('ids', [])])
                return {'ok': True}
            if op == 'milk_add':
                entry = store.add_milk_log(
                    int(p['video_id']),
                    position=float(p.get('position') or 0.0),
                    note=str(p.get('note') or ''),
                    recorded_at=_coerce_recorded_at(p.get('recorded_at')),
                )
                return {
                    'entry': entry,
                    'video_milk': store.video_milk_counts(int(p['video_id'])),
                    'counts': store.counts(),
                }
            if op == 'milk_update':
                rec = _coerce_recorded_at(p.get('recorded_at')) if 'recorded_at' in p else None
                note_val = str(p.get('note') or '') if 'note' in p else None
                store.update_milk_log(int(p['log_id']), note=note_val, recorded_at=rec)
                return {'ok': True}
            if op == 'milk_delete':
                if not store.delete_milk_log(int(p['log_id'])):
                    raise ValueError('牛奶记录不存在。')
                return {'ok': True, 'counts': store.counts()}
            if op == 'milk_stats':
                raw_year = p.get('year')
                year = None if raw_year in (None, '', 'all') else int(raw_year)
                raw_month = p.get('month')
                month = None if raw_month in (None, '') else int(raw_month)
                date = p.get('date') or None
                vid = int(p['video_id']) if p.get('video_id') not in (None, '') else None
                snap = tuple(p['snapshot_key']) if p.get('snapshot_key') else None
                q = str(p.get('q') or '')
                sort = str(p.get('sort') or 'count')
                return {
                    'years': store.milk_years(),
                    'summary': store.milk_summary(year=year),
                    'daily': self._milk_daily_map(store, year),
                    'timeline': store.milk_timeline(
                        year=year, month=month, date=date, video_id=vid, snapshot_key=snap, query=q,
                    ),
                    'videos': store.milk_video_stats(year=year, month=month, query=q, sort=sort),
                    'counts': store.counts(),
                }
            if op == 'milk_signature':
                sig = store.milk_signature()
                return {'sig': list(sig), 'counts': store.counts()}
            if op == 'duplicates_scan':
                return self._duplicates_scan(store, p)
            if op == 'duplicates_trash':
                return self._duplicates_trash(store, p)
            if op == 'play_video':
                return self._play_video(store, int(p['id']), start_at=p.get('start_at'), external=bool(p.get('external')))
            if op == 'open_folder':
                v = store.video(int(p['id']))
                target = resolve_video(v['root'], v['relative_path'])
                if not target.is_file():
                    raise ValueError(f'请先接入“{v["source_name"]}”对应的硬盘：\n{target}')
                subprocess.Popen(['explorer.exe', '/select,', str(target)])
                return {'ok': True}
            if op == 'copy_paths':
                paths = []
                sources = {s['id']: Path(s['root']) for s in store.sources()}
                for vid in p.get('ids', []):
                    v = store.video(int(vid))
                    paths.append(Path(v['root']) / v['relative_path'])
                for f in p.get('folders', []):
                    root = sources.get(int(f['source_id']))
                    if root and f.get('relative_path'):
                        paths.append(root / f['relative_path'])
                if not paths:
                    raise ValueError('没有可复制的项目。')
                copy_paths(paths, bool(p.get('cut')))
                return {'count': len(paths)}
            if op == 'paste_into':
                sid = int(p['source_id'])
                folder = p.get('folder') or ''
                count = paste_files(store, sid, folder, 0, on_before_move=lambda _: self.player.close_window())
                return {'count': count}
            if op == 'save_prefs':
                return {'prefs': _save_prefs(store, p.get('prefs', {}))}
            raise ValueError(f'未知操作：{op}')
        finally:
            store.close(checkpoint=False)

    def _bootstrap(self, store):
        sources = store.sources()
        folder_meta_raw = store.folder_metadata()
        folder_meta = {
            f'{sid}:{path}': meta for (sid, path), meta in folder_meta_raw.items()
        }
        folders_by_source = {}
        for s in sources:
            sid = s['id']
            items = []
            for path in store.folders(sid):
                meta = folder_meta_raw.get((sid, path.casefold()), {})
                items.append({
                    'path': path,
                    'name': path.rsplit('/', 1)[-1],
                    'parent': path.rpartition('/')[0],
                    'pinned': bool(meta.get('pinned')),
                    'favorite': meta.get('favorite', 0),
                })
            folders_by_source[str(sid)] = items
        counts = store.counts()
        fav_folder_count = sum(1 for m in folder_meta_raw.values() if m.get('favorite'))
        counts['favorites_total'] = counts['favorites'] + fav_folder_count
        return {
            'version': __version__,
            'db_path': str(self.db_path),
            'sources': sources,
            'collections': store.collections(),
            'counts': counts,
            'tags': [{'tag': t, 'count': c} for t, c in store.tags()],
            'folder_meta': folder_meta,
            'folders_by_source': folders_by_source,
            'prefs': _load_prefs(self.db_path),
            'milk_years': store.milk_years(),
            'states': list(STATES),
        }

    def _list(self, store, p):
        sid = int(p['source_id']) if p.get('source_id') not in (None, '') else None
        folder = p.get('folder') or ''
        collection_id = int(p['collection_id']) if p.get('collection_id') not in (None, '') else None
        tag = p.get('tag') or None
        state = p.get('state') or None
        favorite = bool(p.get('favorite'))
        continue_only = bool(p.get('continue_watching'))
        q = str(p.get('q') or '')
        sort = str(p.get('sort') or 'name')
        sort_desc = bool(p.get('sort_desc'))

        folder_meta = store.folder_metadata()
        source_names = store.source_names()
        hierarchical = (
            sid is not None and not tag and not q.strip() and state not in STATES
            and collection_id is None and not favorite and not continue_only
        )
        rows = store.videos(
            query=q, source_id=sid, folder=folder or None, collection_id=collection_id,
            tag=tag, state=state, favorite=favorite, recursive=not hierarchical,
        )
        folders = []
        if hierarchical:
            for d in store.child_folders(sid, folder):
                meta = folder_meta.get((sid, d['relative_path'].casefold()), {})
                folders.append({
                    'source_id': sid,
                    'source_name': source_names.get(sid, ''),
                    'name': d['name'],
                    'relative_path': d['relative_path'],
                    'video_count': d['video_count'],
                    'cover_ids': d.get('cover_ids', []),
                    'pinned': bool(meta.get('pinned')),
                    'favorite': meta.get('favorite', 0),
                    'tags': meta.get('tags', []),
                    'opens': meta.get('opens', 0),
                })
        elif favorite or tag:
            if state not in STATES:
                covers = store.navigation_covers()
                wanted_tag = tag.casefold() if tag else ''
                q_cf = q.strip().casefold()
                for s in store.sources():
                    s_id = s['id']
                    if sid is not None and s_id != sid:
                        continue
                    for path in store.folders(s_id):
                        meta = folder_meta.get((s_id, path.casefold()), {})
                        matched = (wanted_tag in [t.casefold() for t in meta.get('tags', [])]) if tag else bool(meta.get('favorite'))
                        if not matched or (q_cf and q_cf not in path.casefold()):
                            continue
                        cid = covers.get((s_id, path.casefold()))
                        folders.append({
                            'source_id': s_id,
                            'source_name': source_names.get(s_id, ''),
                            'name': path.rsplit('/', 1)[-1],
                            'relative_path': path,
                            'video_count': None,
                            'cover_ids': [cid] if cid is not None else [],
                            'pinned': bool(meta.get('pinned')),
                            'favorite': meta.get('favorite', 0),
                            'tags': meta.get('tags', []),
                            'opens': meta.get('opens', 0),
                        })

        folders.sort(key=lambda f: (not f['pinned'], -f['favorite'], f['name'].casefold()))

        if continue_only:
            c_ids = store.continue_watching_ids()
            c_rank = {vid: i for i, vid in enumerate(c_ids)}
            recent = [int(x) for x in _load_prefs(store.path).get('recent_played', [])
                      if isinstance(x, int) or (isinstance(x, str) and x.isdigit())]
            r_rank = {vid: i for i, vid in enumerate(recent)}
            rows = [r for r in rows if r['id'] in c_rank]
            rows.sort(key=lambda r: (0, r_rank[r['id']]) if r['id'] in r_rank else (1, c_rank[r['id']]))

        vid_ids = [r['id'] for r in rows]
        thumb_ids = store.thumbnailed_video_ids(vid_ids)
        pb_map = store.playback_map(vid_ids)
        milk_map = self._milk_counts_map(store)
        for r in rows:
            r['has_thumb'] = r['id'] in thumb_ids
            yc, tc = milk_map.get(r['id'], (0, 0))
            r['milk_year'] = yc
            r['milk_total'] = tc
            pb = pb_map.get(r['id']) or {}
            r['play_position'] = pb.get('position', 0.0)
            r['play_duration'] = pb.get('duration', 0.0)
            r['play_ratio'] = pb.get('ratio', 0.0)
            r.pop('root', None)

        if collection_id is None and not continue_only:
            if sort == 'opens':
                rows.sort(key=lambda r: r.get('opens', 0), reverse=not sort_desc)
            elif sort == 'size':
                rows.sort(key=lambda r: r.get('size', 0), reverse=not sort_desc)
            elif sort == 'modified':
                rows.sort(key=lambda r: r.get('modified', 0), reverse=not sort_desc)
            elif sort == 'duration':
                rows.sort(key=lambda r: r.get('duration') or 0, reverse=not sort_desc)
            elif sort == 'milk':
                rows.sort(key=lambda r: (r['milk_year'], r['milk_total']), reverse=not sort_desc)
            else:
                rows.sort(key=lambda r: r['name'].casefold(), reverse=sort_desc)
            # Keep favorites floating first (matching classic behavior unless explicitly sorting by milk/size/etc.).
            if sort == 'name' and not sort_desc:
                rows.sort(key=lambda r: -r['favorite'])

        return {
            'videos': rows,
            'folders': folders,
            'tags': [{'tag': t, 'count': c} for t, c in store.tags(sid)],
            'hierarchical': hierarchical,
        }

    def _video_detail(self, store, vid):
        v = store.video(vid)
        v['has_thumb'] = vid in store.thumbnailed_video_ids([vid])
        v['playback'] = store.playback(vid)
        v['markers'] = store.markers(vid)
        v['milk'] = store.video_milk_counts(vid)
        v['collection_ids'] = [
            r[0] for r in store.db.execute('SELECT collection_id FROM collection_items WHERE video_id=?', (vid,))
        ]
        v.pop('root', None)
        return v

    def _duplicates_scan(self, store, p):
        raw_prec = p.get('precision', 'seconds')
        precision = 'milliseconds' if raw_prec in ('ms', 'milliseconds') else 'seconds'
        same_res = bool(p.get('same_resolution', True))
        scan_all = bool(p.get('all', True))
        sid = int(p['source_id']) if p.get('source_id') not in (None, '') else None
        folder = p.get('folder') or ''
        groups = find_duplicates(
            store.db, precision,
            source_id=None if scan_all else sid,
            folder='' if scan_all else folder,
            same_resolution=same_res,
        )
        if scan_all and sid is not None:
            groups = [g for g in groups if g[0][0] == sid]
        source_map = {s['id']: s for s in store.sources()}
        thumb_ids = store.thumbnailed_video_ids([r.video_id for _, rows in groups for r in rows])
        result = []
        for (group_sid, _, _), rows in groups:
            src = source_map.get(group_sid)
            root = Path(src['root']) if src else None
            items = []
            for r in rows:
                try:
                    rel = r.path.relative_to(root).as_posix() if root else r.path.name
                except ValueError:
                    rel = store.video(r.video_id)['relative_path']
                items.append({
                    'id': r.video_id,
                    'name': r.path.name,
                    'relative_path': rel,
                    'source_name': src['name'] if src else '',
                    'width': r.width,
                    'height': r.height,
                    'size': r.size,
                    'ms': r.ms,
                    'has_thumb': r.video_id in thumb_ids,
                    'stamp': [group_sid, rel, r.size, r.modified],
                })
            result.append(items)
        return {'groups': result}

    def _duplicates_trash(self, store, p):
        items = p.get('items') or []
        if not items:
            return {'removed': 0}
        self.player.close_window()
        removed = 0
        for item in items:
            vid = int(item['id'])
            v = store.video(vid)
            expected = [v['source_id'], v['relative_path'], v['size'], v['modified']]
            if item.get('stamp') != expected:
                raise ValueError(f'视频「{v["name"]}」已变化，请重新扫描查重后再试。')
            cand = Candidate(
                Path(v['root']) / v['relative_path'], v['size'],
                v.get('width') or 0, v.get('height') or 0, 0, vid, v['modified'],
            )
            remove_candidate(store, cand, True)
            removed += 1
        return {'removed': removed}

    def _play_video(self, store, vid, *, start_at=None, external=False):
        v = store.video(vid)
        target = resolve_video(v['root'], v['relative_path'])
        if not target.is_file():
            raise ValueError(f'请接入“{v["source_name"]}”对应的硬盘：\n{target}\n\n若盘符改变，请编辑资料源根目录；若文件已移动，请重新定位。')
        if target.suffix.lower() not in VIDEO_EXTENSIONS:
            raise ValueError('只能打开支持的视频格式。')
        if external:
            os.startfile(str(target))
            store.record_video_open(vid)
            _record_recent_played(store, vid)
            return {'ok': True, 'external': True}
        _record_recent_played(store, vid)
        self.player.play(vid, start_at=None if start_at is None else float(start_at))
        return {'ok': True}

    def _open_mobile_link(self):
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
                    return {'message': '已打开手机连接窗口（局域网共享）。'}
        script = Path(__file__).resolve().parents[1] / 'mobile' / 'share.py'
        if not getattr(sys, 'frozen', False) and script.is_file():
            subprocess.Popen([sys.executable, str(script)], cwd=str(script.parent))
            return {'message': '已启动手机连接服务（局域网共享）。'}
        raise ValueError('未找到手机连接组件（XueJi-Android-Link.exe）。')

    def _start_scan(self, sid):
        with self._scan_lock:
            if self._scan_state.get('running'):
                raise ValueError('已有目录扫描正在进行中。')
            store = self._open_store()
            try:
                source = store.source(sid)
                cached = store.media_cache(sid)
            finally:
                store.close(checkpoint=False)
            self._scan_cancel = threading.Event()
            self._scan_state = {
                'running': True, 'source_id': sid, 'source_name': source['name'],
                'found': 0, 'done': False, 'error': None, 'summary': None,
            }

        def worker():
            try:
                entries = scan(
                    source['root'],
                    cancelled=self._scan_cancel.is_set,
                    progress=lambda count: self._update_scan(found=count),
                    cached_media=cached,
                )
                s = self._open_store()
                try:
                    summary = s.apply_scan(sid, entries)
                finally:
                    s.close(checkpoint=False)
                self._update_scan(running=False, done=True, summary=summary)
                if self.on_push:
                    self.on_push({'event': 'scan_done', 'source_id': sid, 'summary': summary})
            except ScanCancelled:
                self._update_scan(running=False, done=True, error='已取消扫描，原存档保持不变。')
            except Exception as exc:
                self._update_scan(running=False, done=True, error=str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _update_scan(self, **fields):
        with self._scan_lock:
            self._scan_state.update(fields)

    def _start_thumbs(self, *, source_id=None, video_ids=None, force=False):
        with self._thumb_lock:
            if self._thumb_state.get('running'):
                raise ValueError('已有缩略图生成任务正在运行。')
            store = self._open_store()
            try:
                jobs = store.thumbnail_jobs(source_id=source_id, video_ids=video_ids, force=force)
            finally:
                store.close(checkpoint=False)
            if not jobs:
                self._thumb_state = {'running': False, 'done': 0, 'total': 0, 'saved': 0, 'skipped': 0, 'finished': True, 'error': None}
                return
            self._thumb_cancel = threading.Event()
            self._thumb_state = {
                'running': True, 'done': 0, 'total': len(jobs), 'saved': 0,
                'skipped': 0, 'current': '', 'finished': False, 'error': None,
            }

        def worker():
            saved = skipped = 0
            try:
                for idx, job in enumerate(jobs, start=1):
                    if self._thumb_cancel.is_set():
                        break
                    self._update_thumbs(current=job['name'], done=idx - 1)
                    target = resolve_video(job['root'], job['relative_path'])
                    if not target.is_file():
                        skipped += 1
                        self._update_thumbs(done=idx, skipped=skipped)
                        continue
                    try:
                        img = extract_frame(target, cancelled=self._thumb_cancel.is_set)
                        s = self._open_store()
                        try:
                            if s.set_thumbnail(job, img):
                                saved += 1
                            else:
                                skipped += 1
                        finally:
                            s.close(checkpoint=False)
                    except ThumbnailCancelled:
                        break
                    except Exception:
                        skipped += 1
                    self._update_thumbs(done=idx, saved=saved, skipped=skipped)
                self._update_thumbs(running=False, finished=True)
                if self.on_push:
                    self.on_push({'event': 'thumbs_done', 'saved': saved, 'skipped': skipped})
            except Exception as exc:
                self._update_thumbs(running=False, finished=True, error=str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _update_thumbs(self, **fields):
        with self._thumb_lock:
            self._thumb_state.update(fields)

    def shutdown(self):
        self._scan_cancel.set()
        self._thumb_cancel.set()
        try:
            self.share_manager.stop()
        except Exception:
            pass
        self.player.shutdown()


class DesktopHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def _send(self, status, data, mime='application/json; charset=utf-8', *, cache='no-store', etag=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        if etag:
            self.send_header('ETag', etag)
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self):
        url = urlsplit(self.path)
        path = url.path
        ui = _ui_dir()
        try:
            if path == '/' or path == '/index.html':
                html = (ui / 'index.html').read_text(encoding='utf-8')
                html = html.replace('__XUEJI_TOKEN__', self.server.token)
                return self._send(200, html.encode('utf-8'), 'text/html; charset=utf-8')
            if path == '/app.css':
                return self._send(200, (ui / 'app.css').read_bytes(), 'text/css; charset=utf-8')
            if path == '/app.js':
                return self._send(200, (ui / 'app.js').read_bytes(), 'application/javascript; charset=utf-8')
            m = re.fullmatch(r'/cover/(\d+)', path)
            if m:
                vid = int(m.group(1))
                with closing(sqlite3.connect(self.server.db_path.as_uri() + '?mode=ro', uri=True)) as db:
                    db.execute('PRAGMA busy_timeout=5000')
                    row = db.execute(
                        '''SELECT t.image FROM thumbnails t JOIN videos v ON v.id=t.video_id
                           WHERE v.id=? AND t.size=v.size AND t.modified=v.modified
                           AND t.relative_path=v.relative_path COLLATE NOCASE''',
                        (vid,),
                    ).fetchone()
                if not row:
                    return self._send(404, b'', 'text/plain')
                img = row[0]
                etag = '"' + hashlib.sha256(img).hexdigest()[:16] + '"'
                if self.headers.get('If-None-Match') == etag:
                    return self._send(304, b'', 'image/png', cache='private, max-age=300', etag=etag)
                return self._send(200, img, 'image/png', cache='private, max-age=300', etag=etag)
            return self._send(404, b'Not Found', 'text/plain')
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except OSError:
            self._send(500, b'Internal Error', 'text/plain')

    def do_POST(self):
        if self.path != '/api':
            return self._send(404, b'{"error":"Not Found"}')
        tok = self.headers.get('X-XueJi-Token', '')
        if not hmac.compare_digest(tok.encode('utf-8'), self.server.token.encode('utf-8')):
            return self._send(403, b'{"error":"Forbidden"}')
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 2_000_000:
                return self._send(413, b'{"error":"Payload too large"}')
            body = json.loads(self.rfile.read(length).decode('utf-8'))
            op = body.get('op')
            result = self.server.controller.handle(op, body)
            return self._send(200, json.dumps(result, ensure_ascii=False).encode('utf-8'))
        except (ValueError, PermissionError, json.JSONDecodeError) as exc:
            return self._send(400, json.dumps({'error': str(exc)}, ensure_ascii=False).encode('utf-8'))
        except (OSError, sqlite3.Error) as exc:
            return self._send(500, json.dumps({'error': str(exc)}, ensure_ascii=False).encode('utf-8'))


class DesktopServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, db_path, controller):
        self.db_path = Path(db_path)
        self.controller = controller
        self.token = secrets.token_hex(32)
        super().__init__(('127.0.0.1', 0), DesktopHandler)


class DesktopBridge:
    """JS-callable native Windows file/folder picker & titlebar theme bridge via pywebview."""
    def __init__(self, controller):
        self.controller = controller
        self.window = None

    def set_theme(self, theme):
        dark = str(theme).lower() == 'dark'
        return {'ok': _apply_webview_titlebar(self.window, dark)}

    def pick_folder(self, title='选择资料源根目录'):
        import webview
        if not self.window:
            return None
        res = self.window.create_file_dialog(webview.FileDialog.FOLDER)
        if res and len(res) > 0:
            return str(res[0])
        return None

    def relink_video(self, video_id):
        import webview
        if not self.window:
            return {'cancelled': True}
        exts = ';'.join('*' + e for e in sorted(VIDEO_EXTENSIONS))
        res = self.window.create_file_dialog(
            webview.FileDialog.OPEN,
            file_types=(f'视频文件 ({exts})', '所有文件 (*.*)'),
        )
        if not res or len(res) == 0:
            return {'cancelled': True}
        store = self.controller._open_store()
        try:
            video = store.video(int(video_id))
            target = Path(res[0]).resolve()
            base = Path(video['root']).resolve()
            if not target.is_relative_to(base):
                return {'error': '该文件不在当前资料源根目录内。若盘符已改变，请先编辑资料源。'}
            if target.suffix.lower() not in VIDEO_EXTENSIONS:
                return {'error': '请选择支持的视频文件。'}
            rel = normalize_relative(target.relative_to(base).as_posix())
            self.controller.player.close_window()
            store.relink_video(int(video_id), rel)
            return {'ok': True, 'relative_path': rel}
        except Exception as exc:
            return {'error': str(exc)}
        finally:
            store.close(checkpoint=False)

    def export_backup(self):
        import webview
        if not self.window:
            return {'cancelled': True}
        default_name = f'学迹备份-{datetime.now():%Y%m%d-%H%M%S}.xueji'
        res = self.window.create_file_dialog(
            webview.FileDialog.SAVE,
            save_filename=default_name,
            file_types=('学迹存档 (*.xueji)',),
        )
        if not res:
            return {'cancelled': True}
        dest = res[0] if isinstance(res, (list, tuple)) else str(res)
        if not dest.lower().endswith('.xueji'):
            dest += '.xueji'
        store = self.controller._open_store()
        try:
            store.backup(dest)
            return {'ok': True, 'path': dest}
        except Exception as exc:
            return {'error': str(exc)}
        finally:
            store.close(checkpoint=False)

    def restore_backup(self):
        import webview
        if not self.window:
            return {'cancelled': True}
        res = self.window.create_file_dialog(
            webview.FileDialog.OPEN,
            file_types=('学迹存档 (*.xueji;*.sqlite3)', '所有文件 (*.*)'),
        )
        if not res or len(res) == 0:
            return {'cancelled': True}
        src = str(res[0])
        store = self.controller._open_store()
        try:
            self.controller.player.close_window()
            before = store.restore(src)
            return {'ok': True, 'before': str(before)}
        except Exception as exc:
            return {'error': str(exc)}
        finally:
            store.close(checkpoint=False)


def run_desktop(data_dir):
    """Launch the modern WebView2 desktop shell for data_dir."""
    import webview

    data_dir = Path(data_dir)
    db_path = data_dir / 'library.sqlite3'
    # Ensure database schema is initialized/upgraded up front before starting threads.
    init_store = Store(db_path, initialize_schema=True)
    init_store.close(checkpoint=False)

    window_holder = {'window': None}

    def push_event(event):
        win = window_holder.get('window')
        if win is None:
            return
        try:
            payload = json.dumps(event, ensure_ascii=False)
            win.evaluate_js(f'window.onNativeEvent && window.onNativeEvent({payload})')
        except Exception:
            pass

    controller = DesktopController(db_path, on_push=push_event)
    server = DesktopServer(db_path, controller)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    port = server.server_address[1]
    url = f'http://127.0.0.1:{port}/'

    bridge = DesktopBridge(controller)
    prefs = _load_prefs(db_path)
    width = int(prefs.get('web_width', 1360))
    height = int(prefs.get('web_height', 860))
    initial_dark = prefs.get('theme') == 'dark'
    icon_path = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets' / 'app.ico'

    window = webview.create_window(
        '学迹 · 本地学习资料库',
        url=url,
        js_api=bridge,
        width=max(1040, min(1920, width)),
        height=max(680, min(1200, height)),
        min_size=(980, 640),
        background_color='#0B0F17' if initial_dark else '#F6F7FB',
        text_select=False,
    )
    bridge.window = window
    window_holder['window'] = window

    def on_shown():
        _apply_webview_titlebar(window, initial_dark)

    window.events.shown += on_shown

    def on_closing():
        try:
            store = Store(db_path, initialize_schema=False)
            try:
                _save_prefs(store, {'web_width': window.width, 'web_height': window.height})
            finally:
                store.close(checkpoint=True)
        except Exception:
            pass
        controller.shutdown()
        server.shutdown()
        server.server_close()

    window.events.closing += on_closing

    start_kwargs = {'gui': 'edgechromium'}
    if icon_path.exists():
        start_kwargs['icon'] = str(icon_path)
    try:
        webview.start(**start_kwargs)
    except TypeError:
        # Older pywebview builds may not accept `icon` kwarg on Windows.
        webview.start(gui='edgechromium')
    finally:
        controller.shutdown()
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
    return 0
