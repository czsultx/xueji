"""Paired local network companion for XueJi Android."""
from contextlib import closing
import gzip
import hashlib
import hmac
import html
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import qrcode

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from catalog import catalog, Store
from xueji.catalog_service import StorePool
from xueji.subtitles import SubtitleService

_EXTRA_MIME = {
    '.mp4': 'video/mp4',
    '.m4v': 'video/mp4',
    '.mkv': 'video/x-matroska',
    '.webm': 'video/webm',
    '.mov': 'video/quicktime',
    '.avi': 'video/x-msvideo',
    '.wmv': 'video/x-ms-wmv',
    '.flv': 'video/x-flv',
    '.ts': 'video/mp2t',
    '.mts': 'video/mp2t',
    '.m2ts': 'video/mp2t',
    '.mpg': 'video/mpeg',
    '.mpeg': 'video/mpeg',
    '.vob': 'video/mpeg',
    '.rm': 'application/vnd.rn-realmedia',
    '.rmvb': 'application/vnd.rn-realmedia',
    '.ogv': 'video/ogg',
    '.3gp': 'video/3gpp',
}

_HTML_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "media-src 'self'; "
    "frame-ancestors 'none'"
)

_WRITE_OPS = frozenset({
    'like', 'milk', 'milk_update', 'milk_delete', 'count', 'edit', 'tags',
    'open', 'progress', 'cover', 'marker', 'unmark', 'trash', 'trash_folder',
    'paste', 'source_scan', 'source_add', 'source_edit', 'source_delete',
    'restore', 'collection_new', 'collection_rename', 'collection_delete',
    'collection_add', 'collection_remove', 'collection_move',
    'folder_like', 'folder_count', 'folder_pin', 'folder_tags', 'folder_open',
})

DISCOVERY_PORT = 41888
DEFAULT_SHARE_PORT = 8080

_ASSET_LOCK = threading.Lock()
_ASSET_CACHE = {}
_PLAY_TOKEN_RE = re.compile(r'\{\{(TITLE|VIDEO_ID|DL_URL)\}\}')


def _asset_dir():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
    if (base / 'library.html').is_file():
        return base
    if (base / 'mobile' / 'library.html').is_file():
        return base / 'mobile'
    return Path(__file__).resolve().parent


def _read_asset(filename):
    path = _asset_dir() / filename
    st = path.stat()
    sig = (st.st_mtime_ns, st.st_size)
    with _ASSET_LOCK:
        cached = _ASSET_CACHE.get(filename)
        if cached is not None and cached[0] == sig:
            return cached[1], cached[2]
    raw = path.read_bytes()
    etag = '"' + hashlib.sha256(raw).hexdigest()[:16] + '"'
    with _ASSET_LOCK:
        _ASSET_CACHE[filename] = (sig, raw, etag)
    return raw, etag


def make_qr_svg(data, *, box_size=8, border=3):
    """Render a crisp, standalone SVG QR code (safe for light/dark themes)."""
    qr = qrcode.QRCode(border=border)
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    size = len(matrix) * box_size
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">',
        f'<rect width="{size}" height="{size}" fill="#FFFFFF" rx="12"/>',
    ]
    for y, row in enumerate(matrix):
        py = y * box_size
        for x, on in enumerate(row):
            if on:
                parts.append(f'<rect x="{x * box_size}" y="{py}" width="{box_size}" height="{box_size}" fill="#111827"/>')
    parts.append('</svg>')
    return ''.join(parts)


def _subnet_broadcast(host_ip):
    try:
        net = ipaddress.IPv4Network(f'{host_ip}/24', strict=False)
        return str(net.broadcast_address)
    except ValueError:
        return None


class LanDiscoveryBeacon:
    """UDP LAN auto-discovery responder & NIC-bound broadcaster on port 41888 (never leaks PIN)."""

    def __init__(self, host, port, *, name=None, discovery_port=DISCOVERY_PORT):
        self.host = host
        self.port = int(port)
        self.name = name or socket.gethostname() or '学迹电脑'
        self.discovery_port = int(discovery_port)
        self._stop = threading.Event()
        self._sock = None
        self._threads = []

    def payload_bytes(self):
        from xueji import __version__
        return json.dumps({
            'app': 'xueji',
            'proto': 1,
            'version': __version__,
            'name': self.name,
            'host': self.host,
            'port': self.port,
        }, ensure_ascii=False).encode('utf-8')

    def start(self):
        if self._threads:
            return
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if os.name == 'nt' and hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                except OSError:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(0.5)
            bound = False
            for bind_addr in (('', self.discovery_port), (self.host, self.discovery_port)):
                try:
                    sock.bind(bind_addr)
                    bound = True
                    break
                except OSError:
                    continue
            if bound:
                self._sock = sock
                t_listen = threading.Thread(target=self._listen_loop, args=(sock,), daemon=True)
                t_listen.start()
                self._threads.append(t_listen)
            else:
                sock.close()
        except OSError:
            return
        t_announce = threading.Thread(target=self._announce_loop, daemon=True)
        t_announce.start()
        self._threads.append(t_announce)

    def _listen_loop(self, sock):
        reply = self.payload_bytes()
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                break
            if data and data.startswith(b'XUEJI_DISCOVER'):
                try:
                    sock.sendto(reply, addr)
                except OSError:
                    pass

    def _announce_loop(self):
        msg = self.payload_bytes()
        targets = []
        sub_bcast = _subnet_broadcast(self.host)
        if sub_bcast and sub_bcast != '255.255.255.255':
            targets.append(sub_bcast)
        targets.append('255.255.255.255')
        try:
            bcast = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            bcast.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            try:
                # Bind to the active LAN interface so Windows does not route broadcasts out WSL/VPN adapters.
                bcast.bind((self.host, 0))
            except OSError:
                pass
        except OSError:
            return
        try:
            while not self._stop.is_set():
                for dest in targets:
                    try:
                        bcast.sendto(msg, (dest, self.discovery_port))
                    except OSError:
                        pass
                self._stop.wait(2.5)
        finally:
            try:
                bcast.close()
            except OSError:
                pass

    def stop(self):
        self._stop.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        threads, self._threads = list(self._threads), []
        for t in threads:
            if t.is_alive():
                t.join(timeout=1.0)


def play_page(video_id, name):
    raw, _ = _read_asset('player.html')
    template = raw.decode('utf-8')
    title = html.escape(name)
    dl_url = f'/download/{int(video_id)}?{urlencode({"name": name})}'
    subs = {
        'TITLE': title,
        'VIDEO_ID': str(int(video_id)),
        'DL_URL': html.escape(dl_url, quote=True),
    }
    rendered = _PLAY_TOKEN_RE.sub(lambda m: subs[m.group(1)], template)
    return rendered.encode('utf-8')


def page(title, body):
    return (
        """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
        <style>*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px 18px;background:#F6F7FB;color:#111827;font:15.5px/1.5 system-ui,-apple-system,'PingFang SC','Microsoft YaHei UI',sans-serif}
        .card{width:100%;max-width:400px;background:#fff;border:1px solid rgba(15,23,42,.08);border-radius:20px;padding:26px 24px;box-shadow:0 10px 30px rgba(15,23,42,.07)}
        h1{margin:0 0 10px;font-size:22px;letter-spacing:-.01em}a{color:#4F63E7;font-weight:600;text-decoration:none}
        form{display:flex;flex-direction:column;gap:12px;margin-top:8px}
        input{font:inherit;padding:12px 14px;border-radius:12px;border:1px solid #D5DCE6;background:#F8FAFC;font-size:18px;letter-spacing:.12em;text-align:center;outline:0}
        input:focus{border-color:#4F63E7;background:#fff}
        button{font:inherit;padding:12px 16px;border:0;border-radius:12px;background:#4F63E7;color:#fff;font-weight:700;cursor:pointer}</style>
        <div class=card><h1>""" + html.escape(title) + '</h1>' + body + '</div>'
    ).encode('utf-8')


def guess_video_mime(filename):
    ext = Path(filename).suffix.lower()
    return _EXTRA_MIME.get(ext) or mimetypes.guess_type(filename)[0] or 'application/octet-stream'


def extract_session_cookie(raw_header):
    if not raw_header:
        return ''
    jar = SimpleCookie()
    try:
        jar.load(raw_header)
    except Exception:
        return ''
    morsel = jar.get('session')
    return morsel.value if morsel is not None else ''


def _default_route_ip():
    """Probe the OS default-route local IPv4 without sending any packets on the wire."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1', 80))
            ip = s.getsockname()[0]
            addr = ipaddress.ip_address(ip)
            if addr.version == 4 and addr.is_private and not addr.is_loopback and not addr.is_link_local:
                return ip
    except (OSError, ValueError):
        pass
    return None


def discover_lan_ips():
    primary = _default_route_ip()
    try:
        raw = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        raw = []
    if primary:
        raw = [primary, *raw]
    ips = []
    for ip in dict.fromkeys(raw):
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.version == 4 and addr.is_private and not addr.is_loopback and not addr.is_link_local:
            ips.append(ip)
    ips.sort(key=lambda ip: (0 if ip == primary else 1, 0 if ip.startswith('192.168.') else 1 if ip.startswith('10.') else 2, ip))
    return ips


class ShareServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def rotate_credentials(self):
        with self.auth_lock:
            self.pin = f'{secrets.randbelow(10**8):08}'
            self.token = secrets.token_hex(32)
            self.attempts.clear()
            return self.pin


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    socket_timeout = 15

    def setup(self):
        super().setup()
        if hasattr(self.connection, 'settimeout'):
            self.connection.settimeout(self.socket_timeout)

    def log_message(self, *args):
        pass

    def _check_host(self):
        addr = getattr(self.server, 'server_address', None)
        if not addr or len(addr) < 2 or not addr[0] or addr[0] in ('0.0.0.0', ''):
            return True
        host = (self.headers.get('Host') or '').strip().lower()
        if not host:
            return False
        expected = f'{addr[0]}:{addr[1]}'.lower()
        if host == expected:
            return True
        if addr[1] == 80 and host == addr[0].lower():
            return True
        return False

    def _is_authed(self):
        token = extract_session_cookie(self.headers.get('Cookie', ''))
        if not token:
            return False
        with self.server.auth_lock:
            expected = self.server.token
        return hmac.compare_digest(token.encode('utf-8'), expected.encode('utf-8'))

    def _accepts_gzip(self):
        return 'gzip' in (self.headers.get('Accept-Encoding') or '').lower()

    def send(self, status, data, mime='text/html; charset=utf-8', cookie=None, cache='no-store',
             etag=None, location=None, head_only=False):
        compressed = False
        if (data and len(data) >= 1024 and self._accepts_gzip()
                and (mime.startswith('text/') or mime.startswith('application/json'))):
            data = gzip.compress(data, compresslevel=5)
            compressed = True
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        if compressed:
            self.send_header('Content-Encoding', 'gzip')
            self.send_header('Vary', 'Accept-Encoding')
        if mime.startswith('text/html'):
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy', _HTML_CSP)
        if etag:
            self.send_header('ETag', etag)
        if location:
            self.send_header('Location', location)
        if cookie:
            self.send_header('Set-Cookie', f'session={cookie}; HttpOnly; SameSite=Strict; Path=/')
        self.end_headers()
        if data and not head_only:
            self.wfile.write(data)

    def _run_catalog_rpc(self, args, allow_file_ops):
        srv = self.server
        op = args.get('op') if isinstance(args, dict) else None
        pool = getattr(srv, 'pool', None)
        heavy_lock = getattr(srv, 'heavy_lock', None)
        if op in ('source_scan', 'paste', 'backup', 'restore'):
            def _exec_heavy():
                if op == 'restore' and pool is not None:
                    pool.close_all()
                store = Store(srv.db, initialize_schema=False)
                try:
                    return catalog(store, args, allow_file_ops=allow_file_ops)
                finally:
                    store.close(checkpoint=(op == 'restore'))
                    if pool is not None:
                        pool.invalidate_covers()
            if heavy_lock is not None:
                with heavy_lock:
                    return _exec_heavy()
            return _exec_heavy()

        with srv.lock:
            if pool is not None:
                store = pool.get_store()
                result = catalog(store, args, allow_file_ops=allow_file_ops)
                if op in ('cover', 'trash', 'trash_folder', 'source_delete'):
                    pool.invalidate_covers()
                return result
            store = Store(srv.db, initialize_schema=False)
            try:
                return catalog(store, args, allow_file_ops=allow_file_ops)
            finally:
                store.close(checkpoint=False)

    def _get_subtitle_service(self):
        srv = self.server
        svc = getattr(srv, 'subtitle_service', None)
        if svc is not None:
            return svc
        with srv.lock:
            svc = getattr(srv, 'subtitle_service', None)
            if svc is None:
                svc = SubtitleService(srv.db)
                srv.subtitle_service = svc
                srv._owns_subtitle_service = True
            return svc

    def _run_subtitle_rpc(self, args):
        op = args.get('op')
        svc = self._get_subtitle_service()
        if op == 'sub_status':
            vid = int(args['id']) if args.get('id') not in (None, '') else None
            st = svc.status(video_id=vid)
            cfg = st['config']
            return {
                'enabled': bool(cfg['enabled']),
                'allow_mobile': bool(cfg['allow_mobile']),
                'display_mode': cfg['display_mode'],
                'source_lang': cfg['source_lang'],
                'target_lang': cfg['target_lang'],
                'video_cache': st['video_cache'],
                'live': st['live'],
            }
        if op == 'sub_start':
            vid = int(args['id'])
            return svc.start_live(
                vid,
                position=float(args.get('position') or 0.0),
                source_lang=args.get('source_lang'),
                display_mode=args.get('mode'),
                owner='mobile',
                require_mobile_permission=True,
            )
        if op == 'sub_seek':
            return svc.seek_live(int(args['id']), float(args.get('position') or 0.0))
        if op == 'sub_stop':
            return svc.stop_live()
        raise ValueError('未知字幕操作')

    def do_POST(self):
        if not self._check_host():
            return self.send_error(403)
        if self.path == '/library':
            if (not self._is_authed()
                    or self.headers.get('X-XueJi') != 'catalog'
                    or self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json'):
                return self.send_error(403)
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 800_000:
                    return self.send_error(413)
                args = json.loads(self.rfile.read(length))
                if not isinstance(args, dict):
                    raise ValueError('请求格式无效')
                allow_file_ops = bool(getattr(self.server, 'allow_file_ops', False))
                op = args.get('op')
                if isinstance(op, str) and op.startswith('sub_'):
                    result = self._run_subtitle_rpc(args)
                    return self.send(200, json.dumps(result, ensure_ascii=False).encode('utf-8'), 'application/json')
                result = self._run_catalog_rpc(args, allow_file_ops)
                on_change = getattr(self.server, 'on_change', None)
                if on_change is not None and op in _WRITE_OPS:
                    try:
                        on_change(op)
                    except Exception:
                        pass
                return self.send(200, json.dumps(result, ensure_ascii=False).encode('utf-8'), 'application/json')
            except (ValueError, PermissionError, KeyError, TypeError, json.JSONDecodeError) as exc:
                return self.send(400, json.dumps({'error': str(exc)}, ensure_ascii=False).encode('utf-8'), 'application/json')
            except (OSError, sqlite3.Error):
                return self.send(500, json.dumps({'error': '电脑端处理失败，请检查资料盘和学迹状态。'}, ensure_ascii=False).encode('utf-8'), 'application/json')

        if self.path != '/pair' or not self.headers.get('Content-Length', '').isdigit():
            return self.send_error(400)
        length = int(self.headers['Content-Length'])
        if length > 128:
            return self.send_error(413)
        raw_body = self.rfile.read(length).decode('utf-8', 'replace')
        code = parse_qs(raw_body).get('pin', [''])[0].strip()
        srv = self.server
        client_ip = self.client_address[0] if self.client_address else 'unknown'
        with srv.auth_lock:
            now = time.monotonic()
            # Prune stale IPs opportunistically to keep attempts map bounded
            if len(srv.attempts) > 64:
                for ip_key in list(srv.attempts.keys()):
                    kept = [t for t in srv.attempts[ip_key] if now - t < 60]
                    if kept:
                        srv.attempts[ip_key] = kept
                    else:
                        srv.attempts.pop(ip_key, None)
            recent = [t for t in srv.attempts.get(client_ip, []) if now - t < 60]
            srv.attempts[client_ip] = recent
            if len(recent) >= 8:
                return self.send(429, page('请稍后再试', '一分钟后重新配对。'))
            if not hmac.compare_digest(code.encode('utf-8'), srv.pin.encode('utf-8')):
                recent.append(now)
                return self.send(403, page('配对码错误', '<a href="/">重新输入</a>'))
            srv.attempts.pop(client_ip, None)
            issued_token = srv.token
        self.send(303, b'', 'text/html; charset=utf-8', cookie=issued_token, location='/')

    def do_HEAD(self):
        self._dispatch_get(head_only=True)

    def do_GET(self):
        self._dispatch_get(head_only=False)

    def _dispatch_get(self, *, head_only=False):
        if not self._check_host():
            return self.send_error(403)
        try:
            self.serve(head_only=head_only)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            pass
        except (FileNotFoundError, PermissionError, ValueError):
            self.send_error(404)
        except sqlite3.Error:
            self.send(503, page('资料库暂不可用', '请检查电脑上的学迹资料库。'), head_only=head_only)

    def _lookup_cover(self, vid):
        pool = getattr(self.server, 'pool', None)
        if pool is not None:
            return pool.get_cover(vid)
        with closing(sqlite3.connect(self.server.db.as_uri() + '?mode=ro', uri=True)) as db:
            db.execute('PRAGMA busy_timeout=5000')
            row = db.execute(
                '''SELECT t.image FROM thumbnails t JOIN videos v ON v.id=t.video_id
                   WHERE v.id=? AND v.missing=0 AND t.size=v.size AND t.modified=v.modified
                   AND t.relative_path=v.relative_path COLLATE NOCASE''',
                (vid,),
            ).fetchone()
        if not row:
            return None
        img = row[0]
        return '"' + hashlib.sha256(img).hexdigest()[:16] + '"', img

    def _lookup_video_path(self, vid):
        pool = getattr(self.server, 'pool', None)
        if pool is not None:
            conn = pool._get_ro_conn()
            return conn.execute(
                '''SELECT root,relative_path,v.name FROM videos v JOIN sources s ON s.id=v.source_id
                   WHERE v.id=? AND missing=0''',
                (vid,),
            ).fetchone()
        with closing(sqlite3.connect(self.server.db.as_uri() + '?mode=ro', uri=True)) as db:
            db.execute('PRAGMA busy_timeout=5000')
            return db.execute(
                '''SELECT root,relative_path,v.name FROM videos v JOIN sources s ON s.id=v.source_id
                   WHERE v.id=? AND missing=0''',
                (vid,),
            ).fetchone()

    def serve(self, *, head_only=False):
        if not self._is_authed():
            return self.send(
                401,
                page(
                    '连接电脑',
                    '<form method=post action="/pair">电脑上的配对码<br>'
                    '<input name=pin inputmode=numeric required maxlength=8><button>连接</button></form>',
                ),
                head_only=head_only,
            )
        url = urlsplit(self.path)
        if url.path == '/':
            raw, etag = _read_asset('library.html')
            if self.headers.get('If-None-Match') == etag:
                return self.send(304, b'', 'text/html; charset=utf-8', cache='no-cache', etag=etag, head_only=head_only)
            return self.send(200, raw, 'text/html; charset=utf-8', cache='no-cache', etag=etag, head_only=head_only)

        sub_match = re.fullmatch(r'/subtitles/(\d+)(?:\.(srt|vtt))?', url.path)
        if sub_match:
            vid = int(sub_match.group(1))
            ext = sub_match.group(2)
            qs = parse_qs(url.query)
            svc = self._get_subtitle_service()
            if ext in ('srt', 'vtt'):
                mode = (qs.get('mode') or ['bilingual'])[0]
                text = svc.export_text(vid, fmt=ext, mode=mode)
                raw = (('\ufeff' + text) if ext == 'srt' else text).encode('utf-8')
                mime = 'text/vtt; charset=utf-8' if ext == 'vtt' else 'application/x-subrip; charset=utf-8'
                self.send_response(200)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                if ext == 'srt':
                    self.send_header('Content-Disposition', f'attachment; filename="subtitle-{vid}.srt"')
                self.end_headers()
                if not head_only:
                    self.wfile.write(raw)
                return
            since = int((qs.get('since') or ['0'])[0] or '0')
            pos_raw = (qs.get('pos') or [None])[0]
            pos = float(pos_raw) if pos_raw not in (None, '') else None
            payload = svc.get_cues(vid, since=since, position=pos)
            return self.send(
                200,
                json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                'application/json',
                head_only=head_only,
            )

        match = re.fullmatch(r'/(cover|play|video|download)/(\d+)', url.path)
        if not match:
            return self.send_error(404)
        kind, i = match.groups()
        vid = int(i)

        if kind == 'cover':
            cover = self._lookup_cover(vid)
            if not cover:
                return self.send_error(404)
            etag, img = cover
            if self.headers.get('If-None-Match') == etag:
                return self.send(304, b'', 'image/png', cache='private, max-age=300', etag=etag, head_only=head_only)
            return self.send(200, img, 'image/png', cache='private, max-age=300', etag=etag, head_only=head_only)

        row = self._lookup_video_path(vid)
        if not row:
            return self.send_error(404)
        root = Path(row[0]).resolve(strict=True)
        target = (root / row[1]).resolve(strict=True)
        if not target.is_relative_to(root) or not target.is_file():
            return self.send_error(404)
        if kind == 'play':
            return self.send(200, play_page(vid, row[2]), head_only=head_only)

        with target.open('rb') as stream:
            st = os.fstat(stream.fileno())
            size = st.st_size
            file_etag = f'"{size:x}-{st.st_mtime_ns:x}"'
            requested = self.headers.get('Range')
            if_range = self.headers.get('If-Range')
            if requested and if_range and if_range.strip() != file_etag:
                requested = None
            if size == 0:
                if requested:
                    self.send_response(416)
                    self.send_header('Content-Range', 'bytes */0')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header('Accept-Ranges', 'bytes')
                self.send_header('Content-Type', guess_video_mime(target.name))
                self.send_header('ETag', file_etag)
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return

            start, end = 0, size - 1
            if requested:
                parts = re.fullmatch(r'bytes=(\d*)-(\d*)', requested.strip())
                if parts and any(parts.groups()):
                    a, b = parts.groups()
                    if a:
                        start = int(a)
                        end = min(int(b), size - 1) if b else size - 1
                    else:
                        suffix = int(b)
                        start = max(0, size - suffix) if suffix > 0 else size
                        end = size - 1
                else:
                    start = size
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return

            self.send_response(206 if requested else 200)
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('ETag', file_etag)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cache-Control', 'no-store')
            if requested:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.send_header('Content-Type', guess_video_mime(target.name))
            if kind == 'download':
                ascii_fallback = re.sub(r'[^A-Za-z0-9._-]+', '_', row[2]).strip('_') or f'video_{vid}{target.suffix}'
                self.send_header(
                    'Content-Disposition',
                    f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quote(row[2])}',
                )
            left = end - start + 1
            self.send_header('Content-Length', str(left))
            self.end_headers()
            if head_only:
                return
            if hasattr(self.connection, 'settimeout'):
                self.connection.settimeout(30)
            stream.seek(start)
            while left > 0:
                chunk = stream.read(min(left, 256 * 1024))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def create_server(host, port, db_path, *, allow_file_ops=False, enable_discovery=False,
                  on_change=None, subtitle_service=None):
    with closing(Store(db_path)) as _:
        pass
    srv = ShareServer((host, port), Handler)
    srv.db = Path(db_path)
    srv.pool = StorePool(db_path)
    srv.pin = f'{secrets.randbelow(10**8):08}'
    srv.token = secrets.token_hex(32)
    srv.lock = threading.Lock()
    srv.heavy_lock = threading.Lock()
    srv.auth_lock = threading.Lock()
    srv.attempts = {}
    srv.allow_file_ops = bool(allow_file_ops)
    srv.on_change = on_change
    srv.subtitle_service = subtitle_service
    srv._owns_subtitle_service = False
    srv.beacon = None
    if enable_discovery:
        actual_host, actual_port = srv.server_address
        srv.beacon = LanDiscoveryBeacon(actual_host, actual_port)
        srv.beacon.start()
    return srv


def create_server_preferred(host, db_path, *, preferred_port=DEFAULT_SHARE_PORT, allow_file_ops=False,
                            enable_discovery=True, on_change=None, subtitle_service=None):
    """Try preferred_port first (so phones keep the same address); fall back to OS ephemeral port if busy."""
    pref = int(preferred_port or 0)
    if 1 <= pref <= 65535:
        try:
            return create_server(
                host, pref, db_path,
                allow_file_ops=allow_file_ops,
                enable_discovery=enable_discovery,
                on_change=on_change,
                subtitle_service=subtitle_service,
            )
        except OSError:
            pass
    return create_server(
        host, 0, db_path,
        allow_file_ops=allow_file_ops,
        enable_discovery=enable_discovery,
        on_change=on_change,
        subtitle_service=subtitle_service,
    )


def stop_server_instance(srv):
    if srv is None:
        return
    beacon = getattr(srv, 'beacon', None)
    if beacon is not None:
        try:
            beacon.stop()
        except Exception:
            pass
    try:
        srv.shutdown()
        srv.server_close()
    except OSError:
        pass
    if getattr(srv, '_owns_subtitle_service', False) and getattr(srv, 'subtitle_service', None) is not None:
        try:
            srv.subtitle_service.shutdown()
        except Exception:
            pass
    pool = getattr(srv, 'pool', None)
    if pool is not None:
        try:
            pool.close_all()
        except Exception:
            pass


def main():
    window = tk.Tk()
    window.title('学迹 · 安卓连接')
    frame = ttk.Frame(window, padding=22)
    frame.pack()
    ips = discover_lan_ips()
    ttk.Label(frame, text='选择与手机同一局域网的电脑地址').pack()
    host = ttk.Combobox(frame, values=ips, state='readonly')
    host.pack(pady=10)
    if ips:
        host.current(0)

    allow_writes = tk.BooleanVar(value=False)
    server = None

    def on_mode_change():
        if server is not None:
            server.allow_file_ops = allow_writes.get()

    ttk.Checkbutton(
        frame,
        text='允许手机端管理文件与资料源（移动 / 回收站 / 增删源 / 恢复备份）',
        variable=allow_writes,
        command=on_mode_change,
    ).pack(pady=(0, 8))

    status = ttk.Label(frame, text='手机和电脑连接同一路由器后开启共享。\n默认保护模式：允许浏览、播放、续播、喜欢、标签与标记。')
    canvas = tk.Canvas(frame, width=225, height=225, highlightthickness=0, bg='white')

    def stop_server():
        nonlocal server
        if server is not None:
            stop_server_instance(server)
            server = None

    def toggle():
        nonlocal server
        if server is not None:
            stop_server()
            canvas.pack_forget()
            status.config(text='共享已关闭')
            button.config(text='开启共享')
            host.config(state='readonly')
            return
        local_app = os.environ.get('LOCALAPPDATA') or str(Path.home())
        db = Path(local_app) / 'XueJi' / 'library.sqlite3'
        if not host.get() or not db.is_file():
            return messagebox.showerror('无法开启', '请确认电脑已连入局域网，并已在学迹中添加资料源。')
        try:
            server = create_server_preferred(host.get(), db, preferred_port=DEFAULT_SHARE_PORT, allow_file_ops=allow_writes.get())
        except (OSError, ValueError) as exc:
            return messagebox.showerror('无法开启', str(exc))
        address = '%s:%s' % server.server_address
        qr = qrcode.QRCode(border=3)
        qr.add_data(f'xueji://connect?addr={address}&pin={server.pin}')
        qr.make()
        matrix = qr.get_matrix()
        scale = 225 // len(matrix)
        canvas.delete('all')
        for y, line in enumerate(matrix):
            for x, on in enumerate(line):
                if on:
                    canvas.create_rectangle(x * scale, y * scale, (x + 1) * scale, (y + 1) * scale, fill='black', outline='')
        canvas.pack()
        status.config(text=f'地址  {address}\n配对码  {server.pin}\n用系统相机扫码，或在 App 中输入地址和配对码。')
        host.config(state='disabled')
        button.config(text='停止共享')
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def on_close():
        stop_server()
        window.destroy()

    window.protocol('WM_DELETE_WINDOW', on_close)
    button = ttk.Button(frame, text='开启共享', command=toggle)
    button.pack()
    status.pack(pady=12)
    window.mainloop()


if __name__ == '__main__':
    main()
