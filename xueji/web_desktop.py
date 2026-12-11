"""Modern WebView2 desktop shell backend, native dialog bridge, and libmpv IPC controller."""
from datetime import datetime
import hashlib
import hmac
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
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
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .catalog_service import (
    PooledHTTPServer,
    StorePool,
    build_milk_stats_payload,
    coerce_recorded_at,
    enrich_videos,
    scan_duplicates_payload,
    sort_videos,
)
from .duplicates import Candidate
from .favorites import favorite_nodes
from .file_ops import copy_paths, paste_files
from .paths import has_reparse_component, normalize_relative, resolve_video
from .prefs import load_prefs, record_recent_played, safe_int, save_prefs
from .recycle import remove_candidate
from .scanner import (
    ScanCancelled,
    VIDEO_EXTENSIONS,
    dedupe_folder_paths,
    discover_new_folders,
    resolve_source_folder,
    scan,
    scan_subfolders,
)
from .source_move import MoveCancelled, move_source, plan_source_move
from .store import STATES, Store
from .thumbnails import run_thumbnail_batch, thumbnail_mime
from .win32_ui import InstanceActivator, ProcessJob, activate_webview_window, apply_webview_titlebar_dark

_HTML_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)

_STATIC_LOCK = threading.Lock()
_STATIC_CACHE = {}
_COVER_MUTATING_OPS = frozenset({'cover', 'trash', 'trash_folder', 'source_delete', 'source_scan', 'restore', 'paste'})
_LIGHTWEIGHT_OPS = frozenset({'progress', 'open', 'folder_open', 'playback'})


def _ui_dir():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    return base / 'xueji' / 'desktop_ui'


def _read_static_asset(filename):
    path = _ui_dir() / filename
    st = path.stat()
    sig = (st.st_mtime_ns, st.st_size)
    with _STATIC_LOCK:
        cached = _STATIC_CACHE.get(filename)
        if cached is not None and cached[0] == sig:
            return cached[1], cached[2]
    raw = path.read_bytes()
    etag = '"' + hashlib.sha256(raw).hexdigest()[:16] + '"'
    with _STATIC_LOCK:
        _STATIC_CACHE[filename] = (sig, raw, etag)
    return raw, etag


def _close_proc_quietly(proc):
    if proc is None:
        return
    for stream in (getattr(proc, 'stdin', None), getattr(proc, 'stdout', None), getattr(proc, 'stderr', None)):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except OSError:
                pass
        except OSError:
            pass


class PlayerClient:
    """Manages a persistent child-process Dark Cinema libmpv player over JSON-line stdin/stdout."""

    def __init__(self, db_path, on_event=None):
        self.db_path = Path(db_path)
        self.on_event = on_event
        self._lock = threading.Lock()
        self._proc = None
        self._job = ProcessJob()
        self._closed_ack = threading.Event()

    def _spawn_args(self):
        if getattr(sys, 'frozen', False):
            return [sys.executable, '--player-worker', '--db', str(self.db_path)]
        entry = Path(__file__).resolve().parents[1] / 'main.py'
        return [sys.executable, str(entry), '--player-worker', '--db', str(self.db_path)]

    def _ensure_started(self):
        if self._proc is not None and self._proc.poll() is None:
            return
        old = self._proc
        self._proc = None
        if old is not None:
            _close_proc_quietly(old)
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
        self._job.assign(proc)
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
                if isinstance(event, dict) and event.get('event') == 'closed':
                    self._closed_ack.set()
                if self.on_event:
                    try:
                        self.on_event(event)
                    except Exception:
                        pass
        except OSError:
            pass
        finally:
            self._closed_ack.set()

    def _send(self, payload):
        with self._lock:
            self._ensure_started()
            try:
                self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
                self._proc.stdin.flush()
            except OSError:
                old = self._proc
                self._proc = None
                _close_proc_quietly(old)
                self._ensure_started()
                self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
                self._proc.stdin.flush()

    def play(self, video_id, start_at=None, playlist_ids=None):
        payload = {'cmd': 'play', 'video_id': int(video_id), 'start_at': start_at}
        if playlist_ids:
            payload['playlist_ids'] = [int(x) for x in playlist_ids[:500]]
        self._send(payload)

    def close_window(self, *, wait=True, timeout=2.0):
        proc = None
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                proc = self._proc
                self._closed_ack.clear()
                try:
                    proc.stdin.write(json.dumps({'cmd': 'close'}) + '\n')
                    proc.stdin.flush()
                except OSError:
                    proc = None
        if proc is not None and wait:
            self._closed_ack.wait(timeout=timeout)

    def shutdown(self):
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None:
            if proc.poll() is None:
                try:
                    proc.stdin.write(json.dumps({'cmd': 'quit'}) + '\n')
                    proc.stdin.flush()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=2.5)
                except subprocess.TimeoutExpired:
                    pass
            _close_proc_quietly(proc)
        self._job.close()


def _import_share_module():
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    mobile_dir = root / 'mobile'
    if mobile_dir.is_dir() and str(mobile_dir) not in sys.path:
        sys.path.insert(0, str(mobile_dir))
    import share
    return share


class EmbeddedShareManager:
    """Manages an embedded LAN companion HTTP server + UDP discovery beacon bound to the active catalog DB."""

    def __init__(self, db_path, *, on_change=None):
        self.db_path = Path(db_path)
        self.on_change = on_change
        self._lock = threading.Lock()
        self._server = None
        self._thread = None
        self._qr_svg = ''

    def _status_unlocked(self):
        share_mod = _import_share_module()
        ips = share_mod.discover_lan_ips()
        prefs = load_prefs(self.db_path)
        pref_port = safe_int(prefs.get('share_preferred_port'), share_mod.DEFAULT_SHARE_PORT)
        if not 0 <= pref_port <= 65535:
            pref_port = share_mod.DEFAULT_SHARE_PORT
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
        with srv.auth_lock:
            pin = srv.pin
        address = f'{host}:{port}'
        connect_uri = f'xueji://connect?addr={address}&pin={pin}'
        return {
            'running': True,
            'ips': ips,
            'host': host,
            'port': port,
            'preferred_port': pref_port,
            'pin': pin,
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
            prefs = load_prefs(self.db_path)
            raw_host = (host or '').strip()
            if raw_host:
                if raw_host not in ips and raw_host != '127.0.0.1':
                    raise ValueError('仅允许绑定已检测到的局域网私有 IP 地址。')
                chosen_host = raw_host
            else:
                saved = prefs.get('share_host')
                chosen_host = saved if saved in ips else (ips[0] if ips else '')
            if not chosen_host:
                raise ValueError('未检测到可用的局域网 IP 地址，请先将电脑连接到 Wi-Fi 或路由器。')
            if preferred_port is None:
                pref_port = safe_int(prefs.get('share_preferred_port'), share_mod.DEFAULT_SHARE_PORT)
            else:
                pref_port = int(preferred_port)
            if not 0 <= pref_port <= 65535:
                raise ValueError('端口号必须在 0 到 65535 之间（0 表示自动随机端口）。')
            allow = bool(prefs.get('share_allow_file_ops', False)) if allow_file_ops is None else bool(allow_file_ops)
            create_kwargs = {
                'preferred_port': pref_port,
                'allow_file_ops': allow,
                'enable_discovery': enable_discovery,
            }
            if self.on_change is not None:
                create_kwargs['on_change'] = self.on_change
            try:
                srv = share_mod.create_server_preferred(chosen_host, self.db_path, **create_kwargs)
            except TypeError:
                create_kwargs.pop('on_change', None)
                srv = share_mod.create_server_preferred(chosen_host, self.db_path, **create_kwargs)
            try:
                actual_host, actual_port = srv.server_address
                with srv.auth_lock:
                    pin = srv.pin
                connect_uri = f'xueji://connect?addr={actual_host}:{actual_port}&pin={pin}'
                qr_svg = share_mod.make_qr_svg(connect_uri)
                store = Store(self.db_path, initialize_schema=False)
                try:
                    save_prefs(store, {
                        'share_host': chosen_host,
                        'share_preferred_port': pref_port,
                        'share_allow_file_ops': allow,
                    })
                finally:
                    store.close(checkpoint=False)
                self._server = srv
                self._qr_svg = qr_svg
                self._thread = threading.Thread(target=srv.serve_forever, daemon=True)
                self._thread.start()
            except Exception:
                share_mod.stop_server_instance(srv)
                self._server = None
                self._thread = None
                self._qr_svg = ''
                raise
            return self._status_unlocked()

    def stop(self):
        with self._lock:
            srv, self._server = self._server, None
            thread, self._thread = self._thread, None
            self._qr_svg = ''
            if srv is not None:
                share_mod = _import_share_module()
                share_mod.stop_server_instance(srv)
            if thread is not None and thread.is_alive():
                thread.join(timeout=2.0)
            return self._status_unlocked()

    def set_file_ops(self, allow):
        with self._lock:
            allow = bool(allow)
            if self._server is not None:
                self._server.allow_file_ops = allow
            store = Store(self.db_path, initialize_schema=False)
            try:
                save_prefs(store, {'share_allow_file_ops': allow})
            finally:
                store.close(checkpoint=False)
            return self._status_unlocked()

    def regenerate_pin(self):
        with self._lock:
            if self._server is None:
                raise ValueError('局域网共享尚未开启。')
            share_mod = _import_share_module()
            if hasattr(self._server, 'rotate_credentials'):
                pin = self._server.rotate_credentials()
            else:
                with self._server.auth_lock:
                    self._server.pin = f'{secrets.randbelow(10**8):08}'
                    self._server.token = secrets.token_hex(32)
                    if hasattr(self._server, 'attempts'):
                        self._server.attempts.clear()
                    pin = self._server.pin
            host, port = self._server.server_address
            self._qr_svg = share_mod.make_qr_svg(f'xueji://connect?addr={host}:{port}&pin={pin}')
            return self._status_unlocked()


class DesktopController:
    """Catalog API + background scan/thumbnail workers for the desktop WebView2 UI."""

    def __init__(self, db_path, *, on_push=None):
        self.db_path = Path(db_path)
        self.on_push = on_push
        self.pool = StorePool(self.db_path)
        self.player = PlayerClient(self.db_path, on_event=self._on_player_event)
        self.share_manager = EmbeddedShareManager(self.db_path, on_change=self._on_share_change)
        self._scan_lock = threading.Lock()
        self._scan_state = {'running': False}
        self._scan_cancel = threading.Event()
        self._scan_thread = None
        self._thumb_lock = threading.Lock()
        self._thumb_state = {'running': False}
        self._thumb_cancel = threading.Event()
        self._thumb_thread = None
        self._move_lock = threading.Lock()
        self._move_state = {'running': False}
        self._move_cancel = threading.Event()
        self._move_thread = None
        self._push_lock = threading.Lock()
        self._last_light_push = None
        self._handlers = self._build_dispatch_table()

    def _on_player_event(self, event):
        if not isinstance(event, dict):
            return
        if event.get('event') == 'changed' and event.get('kind') == 'cover':
            self.pool.invalidate_covers(event.get('video_id'))
        if self.on_push and event.get('event') in ('changed', 'error'):
            self.on_push(event)

    def _on_share_change(self, op_name=None, video_id=None):
        op = op_name or ''
        if op in _COVER_MUTATING_OPS:
            if op == 'cover' and video_id not in (None, ''):
                self.pool.invalidate_covers(int(video_id))
            else:
                self.pool.invalidate_covers()
        if not self.on_push:
            return
        if op in _LIGHTWEIGHT_OPS and op != 'open':
            now = time.monotonic()
            with self._push_lock:
                if self._last_light_push is not None and now - self._last_light_push < 15.0:
                    return
                self._last_light_push = now
        vid = None
        if video_id not in (None, ''):
            try:
                vid = int(video_id)
            except (TypeError, ValueError):
                vid = None
        self.on_push({
            'event': 'changed',
            'source': 'mobile',
            'kind': op,
            'op': op,
            'video_id': vid,
        })

    def _open_store(self):
        return Store(self.db_path, initialize_schema=False)

    def _build_dispatch_table(self):
        return {
            'bootstrap': lambda s, p: self._bootstrap(s),
            'list': self._list,
            'video_picker': self._video_picker,
            'video_detail': lambda s, p: self._video_detail(s, int(p['id'])),
            'video_edit': self._op_video_edit,
            'batch_tags': self._op_batch_tags,
            'batch_state': self._op_batch_state,
            'batch_favorite': self._op_batch_favorite,
            'set_like_count': self._op_set_like_count,
            'folder_pin': self._op_folder_pin,
            'folder_open': self._op_folder_open,
            'video_remove_archive': self._op_video_remove_archive,
            'video_trash': self._op_video_trash,
            'source_add': self._op_source_add,
            'source_edit': self._op_source_edit,
            'source_delete': self._op_source_delete,
            'source_move_preview': lambda s, p: plan_source_move(
                s, int(p['source_id']), p.get('dest_parent', ''), p.get('folder_name')
            ),
            'source_move_start': self._op_source_move_start,
            'scan_start': self._op_scan_start,
            'scan_discover_new': self._op_scan_discover_new,
            'scan_resolve_folder': self._op_scan_resolve_folder,
            'scan_folders_start': self._op_scan_folders_start,
            'thumbs_start': self._op_thumbs_start,
            'collection_new': lambda s, p: {'id': s.add_collection(p['name'])},
            'collection_rename': self._op_collection_rename,
            'collection_delete': self._op_collection_delete,
            'collection_add': self._op_collection_add,
            'collection_remove': self._op_collection_remove,
            'collection_move': self._op_collection_move,
            'collection_reorder': self._op_collection_reorder,
            'milk_add': self._op_milk_add,
            'milk_update': self._op_milk_update,
            'milk_delete': self._op_milk_delete,
            'milk_stats': self._op_milk_stats,
            'milk_signature': lambda s, p: {'sig': list(s.milk_signature())},
            'duplicates_scan': self._duplicates_scan,
            'duplicates_trash': self._duplicates_trash,
            'play_video': self._op_play_video,
            'open_folder': self._op_open_folder,
            'copy_paths': self._op_copy_paths,
            'paste_into': self._op_paste_into,
            'save_prefs': lambda s, p: {'prefs': save_prefs(s, p.get('prefs', {}))},
        }

    def handle(self, op, p):
        if not isinstance(op, str):
            raise ValueError('请求操作无效。')
        p = p if isinstance(p, dict) else {}

        if op == 'scan_status':
            with self._scan_lock:
                return dict(self._scan_state)
        if op == 'scan_cancel':
            with self._scan_lock:
                self._scan_cancel.set()
            return {'ok': True}
        if op == 'source_move_status':
            with self._move_lock:
                return dict(self._move_state)
        if op == 'source_move_cancel':
            with self._move_lock:
                self._move_cancel.set()
            return {'ok': True}
        if op == 'thumbs_status':
            with self._thumb_lock:
                return dict(self._thumb_state)
        if op == 'thumbs_cancel':
            with self._thumb_lock:
                self._thumb_cancel.set()
            return {'ok': True}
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

        handler = self._handlers.get(op)
        if handler is None:
            raise ValueError(f'未知操作：{op}')
        with self.pool.borrow_store() as store:
            return handler(store, p)

    # --- Operation handlers ---

    def _op_video_edit(self, store, p):
        vid = int(p['id'])
        store.edit_video(vid, p.get('tags', []), p.get('notes', ''), p.get('state', '未学'))
        return self._video_detail(store, vid)

    def _op_batch_tags(self, store, p):
        ids = [int(x) for x in p.get('ids', [])]
        folders = [(int(f['source_id']), f['relative_path']) for f in p.get('folders', [])]
        tags = p.get('tags', [])
        if ids:
            if p.get('replace'):
                store.set_videos_tags(ids, tags)
            else:
                store.add_tags(ids, tags)
        if folders:
            store.tag_folders(folders, tags, replace=bool(p.get('replace')))
        return {'ok': True}

    def _op_batch_state(self, store, p):
        store.set_state([int(x) for x in p.get('ids', [])], p['state'])
        return {'ok': True}

    def _op_batch_favorite(self, store, p):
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

    def _op_set_like_count(self, store, p):
        folder = None
        if p.get('folder'):
            folder = (int(p['folder']['source_id']), p['folder']['relative_path'])
        vid = int(p['vid']) if p.get('vid') is not None else None
        store.set_like_count(int(p['value']), vid=vid, folder=folder)
        return {'ok': True}

    def _op_folder_pin(self, store, p):
        store.mark_folders([(int(p['source_id']), p['folder'])], 'pinned', bool(p['value']))
        return {'ok': True}

    def _op_folder_open(self, store, p):
        store.record_folder_open(int(p['source_id']), p['folder'])
        return {'ok': True}

    def _op_video_remove_archive(self, store, p):
        ids = [int(x) for x in p.get('ids', [])]
        if ids:
            self.player.close_window()
            store.delete_videos(ids)
            self.pool.invalidate_covers()
        return {'ok': True, 'removed': len(ids)}

    def _op_video_trash(self, store, p):
        ids = [int(x) for x in p.get('ids', [])]
        if not ids:
            return {'removed': 0, 'errors': []}
        self.player.close_window()
        removed = 0
        errors = []
        for vid in ids:
            try:
                v = store.video(vid)
                cand = Candidate(
                    Path(v['root']) / v['relative_path'], v['size'],
                    v.get('width') or 0, v.get('height') or 0, 0, vid, v['modified'],
                )
                remove_candidate(store, cand, True)
                removed += 1
            except (ValueError, OSError) as exc:
                errors.append(str(exc))
        if removed:
            self.pool.invalidate_covers()
        if errors and removed == 0:
            raise ValueError(errors[0])
        return {'removed': removed, 'errors': errors}

    def _op_source_add(self, store, p):
        sid = store.add_source(p['name'], p['root'])
        if p.get('scan'):
            self._start_scan(sid)
        return {'id': sid}

    def _op_source_edit(self, store, p):
        with self._move_lock:
            if self._move_state.get('running'):
                raise ValueError('正在移动资料源，请等待完成后再编辑。')
        store.update_source(int(p['source_id']), p['name'], p['root'])
        return {'ok': True}

    def _op_source_delete(self, store, p):
        with self._move_lock:
            if self._move_state.get('running'):
                raise ValueError('正在移动资料源，请等待完成后再移除。')
        self.player.close_window()
        store.delete_source(int(p['source_id']))
        self.pool.invalidate_covers()
        return {'ok': True}

    def _op_source_move_start(self, store, p):
        sid = int(p['source_id'])
        dest_parent = p.get('dest_parent', '')
        folder_name = p.get('folder_name')
        auto_backup = bool(p.get('auto_backup', True))
        plan = self._start_source_move(sid, dest_parent, folder_name, auto_backup=auto_backup)
        return {'ok': True, 'plan': plan}

    def _op_scan_start(self, store, p):
        self._start_scan(int(p['source_id']))
        return {'ok': True}

    def _op_scan_discover_new(self, store, p):
        sid = int(p['source_id'])
        source = store.source(sid)
        base_folder = p.get('folder') or ''
        top_level_only = bool(p.get('top_level_only'))
        known = store.active_folders(sid)
        return discover_new_folders(
            source['root'],
            known,
            base_folder=base_folder,
            top_level_only=top_level_only,
        )

    def _op_scan_resolve_folder(self, store, p):
        sid = int(p['source_id'])
        source = store.source(sid)
        rel = resolve_source_folder(source['root'], p.get('path', ''))
        return {'relative_path': rel, 'is_root': rel == ''}

    def _op_scan_folders_start(self, store, p):
        sid = int(p['source_id'])
        source = store.source(sid)
        raw_folders = p.get('folders')
        if not isinstance(raw_folders, list) or not raw_folders:
            raise ValueError('请先选择至少一个要扫描的文件夹。')
        resolved = [resolve_source_folder(source['root'], item) for item in raw_folders]
        if any(rel == '' for rel in resolved):
            self._start_scan(sid)
            return {'ok': True, 'full_scan': True}
        clean = dedupe_folder_paths(resolved)
        self._start_folders_scan(sid, clean)
        return {'ok': True, 'full_scan': False, 'folders': clean}

    def _op_thumbs_start(self, store, p):
        sid = int(p['source_id']) if p.get('source_id') is not None else None
        vids = [int(x) for x in p['video_ids']] if p.get('video_ids') is not None else None
        self._start_thumbs(source_id=sid, video_ids=vids, force=bool(p.get('force')))
        return {'ok': True}

    def _op_collection_rename(self, store, p):
        store.rename_collection(int(p['collection_id']), p['name'])
        return {'ok': True}

    def _op_collection_delete(self, store, p):
        store.delete_collection(int(p['collection_id']))
        return {'ok': True}

    def _op_collection_add(self, store, p):
        store.add_to_collection(int(p['collection_id']), [int(x) for x in p.get('ids', [])])
        return {'ok': True}

    def _op_collection_remove(self, store, p):
        store.remove_from_collection(int(p['collection_id']), [int(x) for x in p.get('ids', [])])
        return {'ok': True}

    def _op_collection_move(self, store, p):
        store.move_in_collection(int(p['collection_id']), int(p['video_id']), int(p['direction']))
        return {'ok': True}

    def _op_collection_reorder(self, store, p):
        store.reorder_collection(int(p['collection_id']), [int(x) for x in p.get('ids', [])])
        return {'ok': True}

    def _op_milk_add(self, store, p):
        vid = int(p['video_id'])
        entry = store.add_milk_log(
            vid,
            position=float(p.get('position') or 0.0),
            note=str(p.get('note') or ''),
            recorded_at=coerce_recorded_at(p.get('recorded_at')),
        )
        return {
            'entry': entry,
            'video_milk': store.video_milk_counts(vid),
            'counts': store.counts(),
        }

    def _op_milk_update(self, store, p):
        rec = coerce_recorded_at(p.get('recorded_at')) if 'recorded_at' in p else None
        note_val = str(p.get('note') or '') if 'note' in p else None
        store.update_milk_log(int(p['log_id']), note=note_val, recorded_at=rec)
        return {'ok': True}

    def _op_milk_delete(self, store, p):
        if not store.delete_milk_log(int(p['log_id'])):
            raise ValueError('牛奶记录不存在。')
        return {'ok': True, 'counts': store.counts()}

    def _op_milk_stats(self, store, p):
        raw_year = p.get('year')
        year = None if raw_year in (None, '', 'all') else int(raw_year)
        raw_month = p.get('month')
        month = None if raw_month in (None, '') else int(raw_month)
        date = p.get('date') or None
        vid = int(p['video_id']) if p.get('video_id') not in (None, '') else None
        snap = tuple(p['snapshot_key']) if p.get('snapshot_key') else None
        q = str(p.get('q') or '')
        sort = str(p.get('sort') or 'count')
        return build_milk_stats_payload(
            store,
            year=year,
            month=month,
            date=date,
            video_id=vid,
            snapshot_key=snap,
            query=q,
            sort=sort,
            include_daily=True,
            include_counts=True,
        )

    def _op_play_video(self, store, p):
        return self._play_video(
            store,
            int(p['id']),
            start_at=p.get('start_at'),
            external=bool(p.get('external')),
            playlist_ids=p.get('playlist_ids'),
        )

    def _op_open_folder(self, store, p):
        v = store.video(int(p['id']))
        target = resolve_video(v['root'], v['relative_path'])
        if not target.is_file():
            raise ValueError(f'请先接入“{v["source_name"]}”对应的硬盘：\n{target}')
        subprocess.Popen(['explorer.exe', '/select,', str(target)])
        return {'ok': True}

    def _op_copy_paths(self, store, p):
        paths = []
        ids = [int(x) for x in p.get('ids', [])]
        if ids:
            for v in store.videos_by_ids(ids):
                paths.append(resolve_video(v['root'], v['relative_path']))
        folders = p.get('folders', [])
        if folders:
            sources = {s['id']: Path(s['root']) for s in store.sources()}
            for f in folders:
                root = sources.get(int(f['source_id']))
                raw_rel = f.get('relative_path')
                if not root or not raw_rel:
                    continue
                rel = normalize_relative(raw_rel)
                if has_reparse_component(root, rel):
                    raise ValueError('不支持直接复制或移动符号链接文件夹。')
                base = root.resolve()
                target = (base / rel).resolve()
                if not target.is_relative_to(base):
                    raise ValueError('文件夹路径超出了资料源根目录。')
                paths.append(target)
        if not paths:
            raise ValueError('没有可复制的项目。')
        copy_paths(paths, bool(p.get('cut')))
        return {'count': len(paths)}

    def _op_paste_into(self, store, p):
        sid = int(p['source_id'])
        folder = p.get('folder') or ''
        count = paste_files(store, sid, folder, 0, on_before_move=lambda _: self.player.close_window())
        return {'count': count}

    def _video_picker(self, store, p):
        """Lightweight video list (id, name, source_name) for pickers like Milk backfill."""
        q = str(p.get('q') or '').strip()
        limit = min(500, max(10, safe_int(p.get('limit'), 150)))
        args = []
        where = ['v.missing=0']
        if q:
            needle = '%' + q.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
            where.append("(v.name LIKE ? ESCAPE '!' OR v.relative_path LIKE ? ESCAPE '!')")
            args.extend([needle, needle])
        sql = f'''SELECT v.id, v.name, s.name AS source_name,
                         (SELECT COUNT(*) FROM milk_logs m WHERE m.video_id=v.id) AS milk_total
                  FROM videos v JOIN sources s ON s.id=v.source_id
                  WHERE {' AND '.join(where)}
                  ORDER BY milk_total DESC, v.name COLLATE NOCASE, v.id
                  LIMIT ?'''
        args.append(limit)
        return {'videos': [dict(r) for r in store.db.execute(sql, args)]}

    def _bootstrap(self, store):
        sources = store.sources()
        folder_meta_raw = store.folder_metadata()
        all_folders = store.all_folders_by_source()
        folders_by_source = {}
        for s in sources:
            sid = s['id']
            items = []
            for path in all_folders.get(sid, ()):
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
            'folders_by_source': folders_by_source,
            'prefs': load_prefs(self.db_path),
            'states': list(STATES),
        }

    def _list(self, store, p):
        sid = int(p['source_id']) if p.get('source_id') not in (None, '') else None
        folder = p.get('folder') or ''
        collection_id = int(p['collection_id']) if p.get('collection_id') not in (None, '') else None
        tag = p.get('tag') or None
        state = p.get('state') or None
        favorite = bool(p.get('favorite'))
        fav_tree = bool(p.get('favorite_tree'))
        continue_only = bool(p.get('continue_watching'))
        q = str(p.get('q') or '')
        sort = str(p.get('sort') or 'name')
        sort_desc = bool(p.get('sort_desc'))
        limit = safe_int(p.get('limit'), 0) or None
        offset = max(0, safe_int(p.get('offset'), 0))

        hierarchical = (
            sid is not None and not tag and not q.strip() and state not in STATES
            and collection_id is None and not favorite and not continue_only
        )

        # Favorites hierarchical drill-down (matching classic 1.8 source -> folder -> video tree)
        if favorite and fav_tree and not tag and collection_id is None and not continue_only:
            all_fav_videos = store.videos(query=q, source_id=sid, folder=folder or None, state=state, favorite=True, recursive=True)
            nodes_map = favorite_nodes(all_fav_videos)
            folder_meta = store.folder_metadata()
            source_names = store.source_names()
            if sid is None:
                source_nodes = [n for n in nodes_map.values() if n['parent'] == 'favorites']
                seen_sids = {n['scope']['source_id'] for n in source_nodes}
                fav_sources_from_folders = {
                    s_id for (s_id, _), meta in folder_meta.items() if meta.get('favorite')
                }
                folders = [{
                    'kind': 'source',
                    'source_id': n['scope']['source_id'],
                    'source_name': n['source_name'],
                    'name': n['name'],
                    'relative_path': '',
                    'video_count': n['video_count'],
                    'cover_ids': list(n.get('cover_ids') or []),
                    'pinned': False, 'favorite': 1, 'tags': [], 'opens': 0,
                } for n in source_nodes]
                for extra_sid in sorted(fav_sources_from_folders - seen_sids):
                    if extra_sid in source_names:
                        folders.append({
                            'kind': 'source',
                            'source_id': extra_sid,
                            'source_name': source_names[extra_sid],
                            'name': source_names[extra_sid],
                            'relative_path': '',
                            'video_count': 0,
                            'cover_ids': [],
                            'pinned': False, 'favorite': 1, 'tags': [], 'opens': 0,
                        })
                return {'videos': [], 'folders': folders, 'hierarchical': True, 'favorite_tree': True, 'total_videos': 0, 'has_more': False}
            norm_folder = normalize_relative(folder) if folder else ''
            parent_key_cf = (f'favfolder:{sid}:{norm_folder}' if norm_folder else f'favsource:{sid}').casefold()
            child_nodes = [n for n in nodes_map.values() if n['parent'].casefold() == parent_key_cf]
            folders = []
            for n in child_nodes:
                meta = folder_meta.get((sid, n['relative_path'].casefold()), {})
                folders.append({
                    'kind': 'folder',
                    'source_id': sid,
                    'source_name': source_names.get(sid, ''),
                    'name': n['name'],
                    'relative_path': n['relative_path'],
                    'video_count': n['video_count'],
                    'cover_ids': list(n.get('cover_ids') or []),
                    'pinned': bool(meta.get('pinned')),
                    'favorite': meta.get('favorite', 0),
                    'tags': meta.get('tags', []),
                    'opens': meta.get('opens', 0),
                })
            folders.sort(key=lambda f: (not f['pinned'], -f['favorite'], f['name'].casefold()))
            norm_cf = norm_folder.casefold()
            direct_rows = [
                v for v in all_fav_videos
                if v['relative_path'].rpartition('/')[0].casefold() == norm_cf
            ]
            for v in direct_rows:
                v.pop('cover_id', None)
            enrich_videos(store, direct_rows)
            sort_videos(direct_rows, sort, sort_desc)
            return {
                'videos': direct_rows,
                'folders': folders,
                'hierarchical': True,
                'favorite_tree': True,
                'total_videos': len(direct_rows),
                'has_more': False,
            }

        if continue_only:
            c_ids = store.continue_watching_ids()
            rows = store.videos(
                query=q, source_id=sid, folder=folder or None,
                state=state, favorite=favorite, recursive=True, video_ids=c_ids,
            )
            c_rank = {vid: i for i, vid in enumerate(c_ids)}
            recent = [
                int(x) for x in load_prefs(store.path).get('recent_played', [])
                if (isinstance(x, int) and not isinstance(x, bool)) or (isinstance(x, str) and x.isdigit())
            ]
            r_rank = {vid: i for i, vid in enumerate(recent)}
            rows.sort(key=lambda r: (0, r_rank[r['id']]) if r['id'] in r_rank else (1, c_rank[r['id']]))
            total_videos = len(rows)
            if limit is not None:
                rows = rows[offset:offset + limit]
        else:
            rows, total_videos = store.videos(
                query=q, source_id=sid, folder=folder or None, collection_id=collection_id,
                tag=tag, state=state, favorite=favorite, recursive=not hierarchical,
                limit=limit, offset=offset, sort=sort, sort_desc=sort_desc, with_total=True,
            )

        folders = []
        if offset == 0:
            if hierarchical:
                folder_meta = store.folder_metadata()
                source_names = store.source_names()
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
            elif (favorite or tag) and state not in STATES:
                folder_meta = store.folder_metadata()
                source_names = store.source_names()
                wanted_tag = tag.casefold() if tag else ''
                q_cf = q.strip().casefold()
                # Filter directly from folder_meta instead of scanning every source's folders N+1 times.
                matched_keys = []
                for (s_id, path_cf), meta in folder_meta.items():
                    if sid is not None and s_id != sid:
                        continue
                    if s_id not in source_names:
                        continue
                    if tag:
                        if wanted_tag not in (t.casefold() for t in meta.get('tags', ())):
                            continue
                    elif not meta.get('favorite'):
                        continue
                    if q_cf and q_cf not in path_cf:
                        continue
                    matched_keys.append((s_id, path_cf, meta))
                if matched_keys:
                    covers = store.navigation_covers()
                    canon_map = {}
                    needed_sids = {s_id for s_id, _, _ in matched_keys}
                    for s_id in needed_sids:
                        for canon_path in store.folders(s_id):
                            canon_map[(s_id, canon_path.casefold())] = canon_path
                    for s_id, path_cf, meta in matched_keys:
                        canon_path = canon_map.get((s_id, path_cf))
                        if not canon_path:
                            continue
                        cid = covers.get((s_id, path_cf))
                        folders.append({
                            'source_id': s_id,
                            'source_name': source_names.get(s_id, ''),
                            'name': canon_path.rsplit('/', 1)[-1],
                            'relative_path': canon_path,
                            'video_count': None,
                            'cover_ids': [cid] if cid is not None else [],
                            'pinned': bool(meta.get('pinned')),
                            'favorite': meta.get('favorite', 0),
                            'tags': meta.get('tags', []),
                            'opens': meta.get('opens', 0),
                        })

            folders.sort(key=lambda f: (not f['pinned'], -f['favorite'], f['name'].casefold()))

        enrich_videos(store, rows)

        result = {
            'videos': rows,
            'folders': folders,
            'hierarchical': hierarchical,
            'total_videos': total_videos,
            'has_more': (offset + len(rows)) < total_videos,
        }
        if offset == 0 and (sid is not None or p.get('include_tags')):
            result['tags'] = [{'tag': t, 'count': c} for t, c in store.tags(sid)]
        return result

    def _video_detail(self, store, vid):
        v = store.video(vid)
        v['has_thumb'] = vid in store.thumbnailed_video_ids([vid])
        v['playback'] = store.playback(vid)
        v['markers'] = store.markers(vid)
        v['milk'] = store.video_milk_counts(vid)
        v['collection_ids'] = store.video_collection_ids(vid)
        v.pop('root', None)
        return v

    def _duplicates_scan(self, store, p):
        sid = int(p['source_id']) if p.get('source_id') not in (None, '') else None
        return scan_duplicates_payload(
            store,
            precision=p.get('precision', 'seconds'),
            same_resolution=bool(p.get('same_resolution', True)),
            scan_all=bool(p.get('all', True)),
            source_id=sid,
            folder=p.get('folder') or '',
            recursive=bool(p.get('recursive', False)),
        )

    def _duplicates_trash(self, store, p):
        items = p.get('items') or []
        if not items:
            return {'removed': 0, 'errors': []}
        self.player.close_window()
        removed = 0
        errors = []
        for item in items:
            try:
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
            except (ValueError, OSError) as exc:
                errors.append(str(exc))
        if removed:
            self.pool.invalidate_covers()
        if errors and removed == 0:
            raise ValueError(errors[0])
        return {'removed': removed, 'errors': errors}

    def _play_video(self, store, vid, *, start_at=None, external=False, playlist_ids=None):
        v = store.video(vid)
        target = resolve_video(v['root'], v['relative_path'])
        if not target.is_file():
            raise ValueError(f'请接入“{v["source_name"]}”对应的硬盘：\n{target}\n\n若盘符改变，请编辑资料源根目录；若文件已移动，请重新定位。')
        if target.suffix.lower() not in VIDEO_EXTENSIONS:
            raise ValueError('只能打开支持的视频格式。')
        if external:
            os.startfile(str(target))
            store.record_video_open(vid)
            record_recent_played(store, vid)
            return {'ok': True, 'external': True}
        record_recent_played(store, vid)
        self.player.play(vid, start_at=None if start_at is None else float(start_at), playlist_ids=playlist_ids)
        return {'ok': True}

    def _start_scan(self, sid):
        with self._move_lock, self._scan_lock:
            if self._move_state.get('running'):
                raise ValueError('正在移动资料源，请等待完成后再扫描。')
            if self._scan_state.get('running'):
                raise ValueError('已有目录扫描正在进行中。')
            store = self._open_store()
            try:
                source = store.source(sid)
                cached = store.media_cache(sid)
            finally:
                store.close(checkpoint=False)
            self._scan_cancel.clear()
            self._scan_state = {
                'running': True, 'partial': False, 'source_id': sid, 'source_name': source['name'],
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
                    if self._scan_cancel.is_set():
                        raise ScanCancelled('已取消扫描，原存档保持不变。')
                    s = self._open_store()
                    try:
                        summary = s.apply_scan(sid, entries)
                    finally:
                        s.close(checkpoint=False)
                    self.pool.invalidate_covers()
                    self._update_scan(running=False, done=True, summary=summary)
                    if self.on_push:
                        self.on_push({'event': 'scan_done', 'source_id': sid, 'summary': summary})
                except ScanCancelled:
                    self._update_scan(running=False, done=True, error='已取消扫描，原存档保持不变。')
                except Exception as exc:
                    self._update_scan(running=False, done=True, error=str(exc))

            t = threading.Thread(target=worker, daemon=True)
            self._scan_thread = t
            t.start()

    def _start_folders_scan(self, sid, clean_folders):
        with self._move_lock, self._scan_lock:
            if self._move_state.get('running'):
                raise ValueError('正在移动资料源，请等待完成后再扫描。')
            if self._scan_state.get('running'):
                raise ValueError('已有目录扫描正在进行中。')
            store = self._open_store()
            try:
                source = store.source(sid)
                cached = store.media_cache(sid)
            finally:
                store.close(checkpoint=False)
            self._scan_cancel.clear()
            self._scan_state = {
                'running': True,
                'partial': True,
                'source_id': sid,
                'source_name': source['name'],
                'folders': list(clean_folders),
                'current_folder': clean_folders[0] if clean_folders else '',
                'found': 0,
                'done': False,
                'error': None,
                'summary': None,
            }

            def worker():
                try:
                    snapshots = scan_subfolders(
                        source['root'],
                        clean_folders,
                        cached_media=cached,
                        cancelled=self._scan_cancel.is_set,
                        progress=lambda count, folder='': self._update_scan(found=count, current_folder=folder),
                    )
                    if self._scan_cancel.is_set():
                        raise ScanCancelled('已取消扫描，原存档保持不变。')
                    s = self._open_store()
                    try:
                        summary = s.apply_folder_scans(sid, snapshots)
                    finally:
                        s.close(checkpoint=False)
                    self.pool.invalidate_covers()
                    self._update_scan(running=False, done=True, summary=summary)
                    if self.on_push:
                        self.on_push({'event': 'scan_done', 'source_id': sid, 'partial': True, 'summary': summary})
                except ScanCancelled:
                    self._update_scan(running=False, done=True, error='已取消扫描，原存档保持不变。')
                except Exception as exc:
                    self._update_scan(running=False, done=True, error=str(exc))

            t = threading.Thread(target=worker, daemon=True)
            self._scan_thread = t
            t.start()

    def _update_scan(self, **fields):
        with self._scan_lock:
            self._scan_state.update(fields)

    def _start_source_move(self, sid, dest_parent, folder_name=None, *, auto_backup=True):
        with self._move_lock, self._scan_lock, self._thumb_lock:
            if self._move_state.get('running'):
                raise ValueError('已有资料源移动任务正在进行中。')
            if self._scan_state.get('running'):
                raise ValueError('正在扫描目录，请等待扫描完成后再移动资料源。')
            if self._thumb_state.get('running'):
                raise ValueError('正在生成封面，请等待完成后再移动资料源。')
            store = self._open_store()
            try:
                plan = plan_source_move(store, sid, dest_parent, folder_name)
            finally:
                store.close(checkpoint=False)
            if not plan['ok']:
                raise ValueError(plan['error'])
            self._move_cancel.clear()
            self._move_state = {
                'running': True,
                'done': False,
                'error': None,
                'result': None,
                'phase': 'preparing',
                'source_id': sid,
                'source_name': plan['source_name'],
                'target_dir': plan['target_dir'],
                'mode': plan['mode'],
                'files_done': 0,
                'files_total': plan['file_count'],
                'bytes_done': 0,
                'bytes_total': plan['total_bytes'],
                'current': '',
            }

            def worker():
                s = None
                try:
                    s = self._open_store()
                    result = move_source(
                        s,
                        sid,
                        dest_parent,
                        folder_name,
                        auto_backup=auto_backup,
                        cancelled=self._move_cancel.is_set,
                        progress=lambda info: self._update_move(**info),
                        on_before_move=lambda _plan: self.player.close_window(),
                    )
                    self.pool.invalidate_covers()
                    self._update_move(
                        running=False,
                        done=True,
                        phase='done',
                        result=result,
                        files_done=plan['file_count'],
                        bytes_done=plan['total_bytes'],
                    )
                    if self.on_push:
                        self.on_push({'event': 'move_done', 'result': result})
                except MoveCancelled as exc:
                    self._update_move(running=False, done=True, phase='cancelled', error=str(exc))
                except Exception as exc:
                    self._update_move(running=False, done=True, phase='error', error=str(exc))
                finally:
                    if s is not None:
                        s.close(checkpoint=False)

            t = threading.Thread(target=worker, daemon=True)
            self._move_thread = t
            t.start()
            return plan

    def _update_move(self, **fields):
        with self._move_lock:
            self._move_state.update(fields)

    def _start_thumbs(self, *, source_id=None, video_ids=None, force=False):
        with self._move_lock, self._thumb_lock:
            if self._move_state.get('running'):
                raise ValueError('正在移动资料源，请等待完成后再生成封面。')
            if self._thumb_state.get('running'):
                raise ValueError('已有缩略图生成任务正在运行。')
            store = self._open_store()
            try:
                jobs = store.thumbnail_jobs(source_id=source_id, video_ids=video_ids, force=force)
            finally:
                store.close(checkpoint=False)
            if not jobs:
                self._thumb_state = {
                    'running': False, 'done': 0, 'total': 0, 'saved': 0,
                    'skipped': 0, 'finished': True, 'error': None,
                }
                return
            self._thumb_cancel.clear()
            self._thumb_state = {
                'running': True, 'done': 0, 'total': len(jobs), 'saved': 0,
                'skipped': 0, 'current': '', 'finished': False, 'error': None,
            }

            def worker():
                saved = skipped = 0
                writer = None
                try:
                    writer = self._open_store()

                    def _save_batch(items):
                        try:
                            return writer.set_thumbnails_batch(items)
                        except Exception:
                            saved_one = 0
                            for item_job, item_img in items:
                                try:
                                    if writer.set_thumbnail(item_job, item_img):
                                        saved_one += 1
                                except Exception:
                                    pass
                            return saved_one

                    def _progress(done, sv, sk, current_name):
                        self._update_thumbs(done=done, saved=sv, skipped=sk, current=current_name)

                    saved, skipped = run_thumbnail_batch(
                        jobs,
                        cancelled=self._thumb_cancel.is_set,
                        on_progress=_progress,
                        save_batch_fn=_save_batch,
                        batch_size=25,
                    )
                    self.pool.invalidate_covers()
                    self._update_thumbs(running=False, finished=True, saved=saved, skipped=skipped)
                    if self.on_push:
                        self.on_push({'event': 'thumbs_done', 'saved': saved, 'skipped': skipped, 'video_ids': video_ids or []})
                except Exception as exc:
                    self._update_thumbs(running=False, finished=True, error=str(exc))
                finally:
                    if writer is not None:
                        writer.close(checkpoint=False)

            t = threading.Thread(target=worker, daemon=True)
            self._thumb_thread = t
            t.start()

    def _update_thumbs(self, **fields):
        with self._thumb_lock:
            self._thumb_state.update(fields)

    def quiesce_workers(self, *, stop_share=True, close_player=True, timeout=5.0):
        """Cancel and wait for active background workers and close pooled DB connections."""
        with self._move_lock:
            self._move_cancel.set()
            move_t = self._move_thread
        with self._scan_lock:
            self._scan_cancel.set()
            scan_t = self._scan_thread
        with self._thumb_lock:
            self._thumb_cancel.set()
            thumb_t = self._thumb_thread
        if move_t is not None and move_t.is_alive():
            move_t.join(timeout=timeout)
        if scan_t is not None and scan_t.is_alive():
            scan_t.join(timeout=timeout)
        if thumb_t is not None and thumb_t.is_alive():
            thumb_t.join(timeout=timeout)
        if stop_share:
            try:
                self.share_manager.stop()
            except Exception:
                pass
        if close_player:
            self.player.close_window(wait=True, timeout=min(timeout, 2.5))
        self.pool.close_all()

    def shutdown(self):
        self.quiesce_workers(stop_share=True, close_player=False, timeout=4.0)
        self.player.shutdown()


class DesktopHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    socket_timeout = 15

    def setup(self):
        super().setup()
        if hasattr(self.connection, 'settimeout'):
            self.connection.settimeout(self.socket_timeout)

    def log_message(self, *_):
        pass

    def _expected_origin(self):
        addr = getattr(self.server, 'server_address', None)
        if addr and len(addr) >= 2 and addr[1]:
            return f'127.0.0.1:{addr[1]}'
        return None

    def _check_host(self):
        host = (self.headers.get('Host') or '').strip().lower()
        expected = self._expected_origin()
        if expected is not None:
            return host == expected
        return bool(re.fullmatch(r'127\.0\.0\.1:\d+', host))

    def _has_valid_session_cookie(self):
        expected = getattr(self.server, 'session_cookie', None)
        if not expected:
            return True
        raw_cookie = self.headers.get('Cookie') or ''
        if not raw_cookie:
            return False
        jar = SimpleCookie()
        try:
            jar.load(raw_cookie)
        except Exception:
            return False
        morsel = jar.get('xueji_sid')
        if morsel is None:
            return False
        return hmac.compare_digest(morsel.value.encode('utf-8'), expected.encode('utf-8'))

    def _has_valid_token_header(self):
        tok = self.headers.get('X-XueJi-Token', '')
        return bool(tok) and hmac.compare_digest(tok.encode('utf-8'), self.server.token.encode('utf-8'))

    def _check_post_origin(self):
        sec_site = (self.headers.get('Sec-Fetch-Site') or '').strip().lower()
        if sec_site and sec_site not in ('same-origin', 'none'):
            return False
        origin = (self.headers.get('Origin') or '').strip().lower()
        if origin:
            expected = self._expected_origin()
            if expected is not None:
                return origin == f'http://{expected}'
            return bool(re.fullmatch(r'http://127\.0\.0\.1:\d+', origin))
        return True

    def _send(self, status, data, mime='application/json; charset=utf-8', *, cache='no-store',
              etag=None, extra_headers=None, csp=False):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        if csp:
            self.send_header('Content-Security-Policy', _HTML_CSP)
        if etag:
            self.send_header('ETag', etag)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _consume_boot_nonce(self, query_string):
        lock = getattr(self.server, 'auth_lock', None)
        if not query_string:
            return False
        boot = parse_qs(query_string).get('boot', [''])[0]
        if not boot:
            return False
        if lock is not None:
            with lock:
                nonce = getattr(self.server, 'boot_nonce', None)
                if nonce and hmac.compare_digest(boot.encode('utf-8'), nonce.encode('utf-8')):
                    self.server.boot_nonce = None
                    return True
            return False
        nonce = getattr(self.server, 'boot_nonce', None)
        if nonce and hmac.compare_digest(boot.encode('utf-8'), nonce.encode('utf-8')):
            self.server.boot_nonce = None
            return True
        return False

    def do_GET(self):
        if not self._check_host():
            return self._send(403, b'Forbidden', 'text/plain')
        url = urlsplit(self.path)
        path = url.path
        try:
            if path == '/' or path == '/index.html':
                extra = {}
                if getattr(self.server, 'session_cookie', None):
                    if self._consume_boot_nonce(url.query):
                        cookie_val = f'xueji_sid={self.server.session_cookie}; HttpOnly; SameSite=Strict; Path=/'
                        return self._send(
                            302, b'', 'text/plain',
                            extra_headers={'Set-Cookie': cookie_val, 'Location': '/'},
                        )
                    if not (self._has_valid_session_cookie() or self._has_valid_token_header()):
                        return self._send(403, b'Forbidden', 'text/plain')
                raw_html, _ = _read_static_asset('index.html')
                html = raw_html.decode('utf-8').replace('__XUEJI_TOKEN__', self.server.token)
                return self._send(200, html.encode('utf-8'), 'text/html; charset=utf-8', extra_headers=extra, csp=True)
            if path == '/app.css':
                raw, etag = _read_static_asset('app.css')
                if self.headers.get('If-None-Match') == etag:
                    return self._send(304, b'', 'text/css; charset=utf-8', cache='no-cache', etag=etag)
                return self._send(200, raw, 'text/css; charset=utf-8', cache='no-cache', etag=etag)
            if path == '/app.js':
                raw, etag = _read_static_asset('app.js')
                if self.headers.get('If-None-Match') == etag:
                    return self._send(304, b'', 'application/javascript; charset=utf-8', cache='no-cache', etag=etag)
                return self._send(200, raw, 'application/javascript; charset=utf-8', cache='no-cache', etag=etag)
            mod_match = re.fullmatch(r'/modules/([a-z0-9_-]+\.js)', path)
            if mod_match:
                try:
                    raw, etag = _read_static_asset('modules/' + mod_match.group(1))
                except FileNotFoundError:
                    return self._send(404, b'Not Found', 'text/plain')
                if self.headers.get('If-None-Match') == etag:
                    return self._send(304, b'', 'application/javascript; charset=utf-8', cache='no-cache', etag=etag)
                return self._send(200, raw, 'application/javascript; charset=utf-8', cache='no-cache', etag=etag)
            m = re.fullmatch(r'/cover/(\d+)', path)
            if m:
                if getattr(self.server, 'session_cookie', None):
                    if not (self._has_valid_session_cookie() or self._has_valid_token_header()):
                        return self._send(403, b'Forbidden', 'text/plain')
                sec_site = (self.headers.get('Sec-Fetch-Site') or '').strip().lower()
                if sec_site and sec_site not in ('same-origin', 'none'):
                    return self._send(403, b'Forbidden', 'text/plain')
                vid = int(m.group(1))
                cover = self.server.controller.pool.get_cover(vid)
                if not cover:
                    return self._send(404, b'', 'text/plain')
                etag, img = cover
                mime = thumbnail_mime(img)
                if self.headers.get('If-None-Match') == etag:
                    return self._send(304, b'', mime, cache='private, max-age=300', etag=etag)
                return self._send(200, img, mime, cache='private, max-age=300', etag=etag)
            return self._send(404, b'Not Found', 'text/plain')
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except sqlite3.Error:
            self._send(503, b'Database Busy', 'text/plain')
        except OSError:
            self._send(500, b'Internal Error', 'text/plain')

    def do_POST(self):
        if not self._check_host() or not self._check_post_origin():
            return self._send(403, b'{"error":"Forbidden"}')
        if self.path != '/api':
            return self._send(404, b'{"error":"Not Found"}')
        if not self._has_valid_token_header():
            return self._send(403, b'{"error":"Forbidden"}')
        if getattr(self.server, 'session_cookie', None):
            # When Origin/Cookie session is active, allow valid header token (already verified above).
            pass
        ctype = (self.headers.get('Content-Type') or '').split(';', 1)[0].strip().lower()
        if ctype and ctype != 'application/json':
            return self._send(415, b'{"error":"Unsupported Media Type"}')
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 2_000_000:
                return self._send(413, b'{"error":"Payload too large"}')
            body = json.loads(self.rfile.read(length).decode('utf-8'))
            if not isinstance(body, dict):
                return self._send(400, json.dumps({'error': '请求体必须是 JSON 对象。'}, ensure_ascii=False).encode('utf-8'))
            op = body.get('op')
            result = self.server.controller.handle(op, body)
            return self._send(200, json.dumps(result, ensure_ascii=False).encode('utf-8'))
        except (ValueError, PermissionError, KeyError, TypeError, json.JSONDecodeError) as exc:
            return self._send(400, json.dumps({'error': str(exc)}, ensure_ascii=False).encode('utf-8'))
        except (OSError, sqlite3.Error) as exc:
            return self._send(500, json.dumps({'error': str(exc)}, ensure_ascii=False).encode('utf-8'))


class DesktopServer(PooledHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 64

    def __init__(self, db_path, controller):
        self.db_path = Path(db_path)
        self.controller = controller
        self.token = secrets.token_hex(32)
        self.boot_nonce = secrets.token_hex(24)
        self.session_cookie = secrets.token_hex(24)
        self.auth_lock = threading.Lock()
        super().__init__(('127.0.0.1', 0), DesktopHandler)


class DesktopBridge:
    """JS-callable native Windows file/folder picker & titlebar theme bridge via pywebview."""

    def __init__(self, controller):
        self.controller = controller
        self.window = None

    def set_theme(self, theme):
        dark = str(theme).lower() == 'dark'
        return {'ok': apply_webview_titlebar_dark(self.window, dark)}

    def pick_folder(self, title='选择资料源根目录', directory=''):
        import webview
        if not self.window:
            return None
        kwargs = {}
        if directory:
            try:
                d = Path(directory)
                if d.is_dir():
                    kwargs['directory'] = str(d)
            except OSError:
                pass
        res = self.window.create_file_dialog(webview.FileDialog.FOLDER, **kwargs)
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
            st = target.stat()
            same_file = (st.st_size == video['size'] and st.st_mtime == video['modified'])
            self.controller.player.close_window()
            store.relink_video(int(video_id), rel, preserve_fingerprint=same_file)
            self.controller.pool.invalidate_covers(int(video_id))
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
        self.controller.quiesce_workers(stop_share=True, close_player=True, timeout=5.0)
        store = self.controller._open_store()
        try:
            before = store.restore(src)
            return {'ok': True, 'before': str(before)}
        except Exception as exc:
            return {'error': str(exc)}
        finally:
            store.close(checkpoint=True)
            self.controller.pool.invalidate_covers()


def run_desktop(data_dir, *, instance_identity=None):
    """Launch the modern WebView2 desktop shell for data_dir."""
    import webview

    data_dir = Path(data_dir)
    db_path = data_dir / 'library.sqlite3'
    init_store = Store(db_path, initialize_schema=True)
    init_store.close(checkpoint=False)

    window_holder = {'window': None}

    def push_event(event):
        win = window_holder.get('window')
        if win is None:
            return
        try:
            payload = json.dumps(event, ensure_ascii=True)
            win.evaluate_js(f'window.onNativeEvent && window.onNativeEvent({payload})')
        except Exception:
            pass

    controller = DesktopController(db_path, on_push=push_event)
    server = DesktopServer(db_path, controller)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    port = server.server_address[1]
    url = f'http://127.0.0.1:{port}/?boot={server.boot_nonce}'

    bridge = DesktopBridge(controller)
    prefs = load_prefs(db_path)
    width = safe_int(prefs.get('web_width'), 1360)
    height = safe_int(prefs.get('web_height'), 860)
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
    activator = InstanceActivator(instance_identity, lambda: activate_webview_window(window))

    def on_shown():
        apply_webview_titlebar_dark(window, initial_dark)

    window.events.shown += on_shown

    cleaned_up = {'done': False}

    def _cleanup_all():
        if cleaned_up['done']:
            return
        cleaned_up['done'] = True
        activator.close()
        try:
            store = Store(db_path, initialize_schema=False)
            try:
                save_prefs(store, {'web_width': window.width, 'web_height': window.height})
            finally:
                store.close(checkpoint=False)
        except Exception:
            pass
        controller.shutdown()
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
        try:
            final_store = Store(db_path, initialize_schema=False)
            final_store.close(checkpoint=True)
        except Exception:
            pass

    window.events.closing += _cleanup_all

    start_kwargs = {'gui': 'edgechromium'}
    if icon_path.exists():
        start_kwargs['icon'] = str(icon_path)
    try:
        webview.start(**start_kwargs)
    except TypeError:
        webview.start(gui='edgechromium')
    finally:
        _cleanup_all()
    return 0
