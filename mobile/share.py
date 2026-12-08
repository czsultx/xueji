"""Paired local network companion for XueJi Android."""
from contextlib import closing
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


DISCOVERY_PORT = 41888
DEFAULT_SHARE_PORT = 8080


def _asset_dir():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
    if (base / 'library.html').is_file():
        return base
    if (base / 'mobile' / 'library.html').is_file():
        return base / 'mobile'
    return Path(__file__).resolve().parent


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


class LanDiscoveryBeacon:
    """UDP LAN auto-discovery responder & broadcaster on port 41888 (never leaks pairing PIN)."""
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
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(0.5)
            try:
                sock.bind(('', self.discovery_port))
                self._sock = sock
                t_listen = threading.Thread(target=self._listen_loop, args=(sock,), daemon=True)
                t_listen.start()
                self._threads.append(t_listen)
            except OSError:
                # Port already bound by another instance; still allow outbound announce pulses.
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
        try:
            bcast = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            bcast.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            return
        try:
            while not self._stop.is_set():
                try:
                    bcast.sendto(msg, ('255.255.255.255', self.discovery_port))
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
        self._threads.clear()


def play_page(video_id, name):
    template = (_asset_dir() / 'player.html').read_text(encoding='utf-8')
    title = html.escape(name)
    dl_url = f'/download/{video_id}?{urlencode({"name": name})}'
    rendered = (
        template
        .replace('{{TITLE}}', title)
        .replace('{{VIDEO_ID}}', str(int(video_id)))
        .replace('{{DL_URL}}', html.escape(dl_url, quote=True))
    )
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


def discover_lan_ips():
    try:
        raw = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        raw = []
    ips = []
    for ip in dict.fromkeys(raw):
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.version == 4 and addr.is_private and not addr.is_loopback and not addr.is_link_local:
            ips.append(ip)
    # Prioritize common home/office LAN ranges (192.168.x.x) over virtual adapters (172.x / 10.x).
    ips.sort(key=lambda ip: (0 if ip.startswith('192.168.') else 1 if ip.startswith('10.') else 2, ip))
    return ips


class ShareServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _is_authed(self):
        token = extract_session_cookie(self.headers.get('Cookie', ''))
        return bool(token) and hmac.compare_digest(token.encode('utf-8'), self.server.token.encode('utf-8'))

    def send(self, status, data, mime='text/html; charset=utf-8', cookie=None, cache='no-store', etag=None, location=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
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
        if data:
            self.wfile.write(data)

    def do_POST(self):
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
                allow_file_ops = bool(getattr(self.server, 'allow_file_ops', False))
                op = args.get('op') if isinstance(args, dict) else None
                store = Store(self.server.db, initialize_schema=False)
                try:
                    # Heavy host disk ops run outside the short RPC mutex; SQLite WAL + busy_timeout coordinates DB access.
                    if op in ('source_scan', 'paste', 'backup', 'restore'):
                        result = catalog(store, args, allow_file_ops=allow_file_ops)
                    else:
                        with self.server.lock:
                            result = catalog(store, args, allow_file_ops=allow_file_ops)
                finally:
                    store.close(checkpoint=False)
                return self.send(200, json.dumps(result, ensure_ascii=False).encode('utf-8'), 'application/json')
            except (ValueError, PermissionError, json.JSONDecodeError) as exc:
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
            recent = [t for t in srv.attempts.get(client_ip, []) if now - t < 60]
            srv.attempts[client_ip] = recent
            if len(recent) >= 8:
                return self.send(429, page('请稍后再试', '一分钟后重新配对。'))
            if not hmac.compare_digest(code.encode('utf-8'), srv.pin.encode('utf-8')):
                recent.append(now)
                return self.send(403, page('配对码错误', '<a href="/">重新输入</a>'))
            srv.attempts.pop(client_ip, None)
        self.send(303, b'', 'text/html; charset=utf-8', cookie=srv.token, location='/')

    def do_GET(self):
        try:
            self.serve()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (FileNotFoundError, PermissionError, ValueError):
            self.send_error(404)
        except sqlite3.Error:
            self.send(503, page('资料库暂不可用', '请检查电脑上的学迹资料库。'))

    def serve(self):
        srv = self.server
        if not self._is_authed():
            return self.send(
                401,
                page(
                    '连接电脑',
                    '<form method=post action="/pair">电脑上的配对码<br>'
                    '<input name=pin inputmode=numeric required maxlength=8><button>连接</button></form>',
                ),
            )
        url = urlsplit(self.path)
        if url.path == '/':
            return self.send(200, (_asset_dir() / 'library.html').read_bytes())

        match = re.fullmatch(r'/(cover|play|video|download)/(\d+)', url.path)
        if not match:
            return self.send_error(404)
        kind, i = match.groups()

        with closing(sqlite3.connect(srv.db.as_uri() + '?mode=ro', uri=True)) as db:
            db.execute('PRAGMA busy_timeout=5000')
            if kind == 'cover':
                row = db.execute(
                    '''SELECT t.image FROM thumbnails t JOIN videos v ON v.id=t.video_id
                       WHERE v.id=? AND v.missing=0 AND t.size=v.size AND t.modified=v.modified
                       AND t.relative_path=v.relative_path COLLATE NOCASE''',
                    (i,),
                ).fetchone()
                if not row:
                    return self.send_error(404)
                img = row[0]
                etag = '"' + hashlib.sha256(img).hexdigest()[:16] + '"'
                if self.headers.get('If-None-Match') == etag:
                    return self.send(304, b'', 'image/png', cache='private, max-age=300', etag=etag)
                return self.send(200, img, 'image/png', cache='private, max-age=300', etag=etag)

            row = db.execute(
                '''SELECT root,relative_path,v.name FROM videos v JOIN sources s ON s.id=v.source_id
                   WHERE v.id=? AND missing=0''',
                (i,),
            ).fetchone()
        if not row:
            return self.send_error(404)
        root = Path(row[0]).resolve(strict=True)
        target = (root / row[1]).resolve(strict=True)
        if not target.is_relative_to(root) or not target.is_file():
            return self.send_error(404)
        if kind == 'play':
            return self.send(200, play_page(i, row[2]))

        with target.open('rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            requested = self.headers.get('Range')
            if size == 0:
                if requested:
                    self.send_response(416)
                    self.send_header('Content-Range', 'bytes */0')
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header('Accept-Ranges', 'bytes')
                self.send_header('Content-Type', guess_video_mime(target.name))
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
                    self.end_headers()
                    return

            self.send_response(206 if requested else 200)
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cache-Control', 'no-store')
            if requested:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.send_header('Content-Type', guess_video_mime(target.name))
            if kind == 'download':
                self.send_header('Content-Disposition', f"attachment; filename*=UTF-8''{quote(row[2])}")
            left = end - start + 1
            self.send_header('Content-Length', str(left))
            self.end_headers()
            stream.seek(start)
            while left > 0:
                chunk = stream.read(min(left, 256 * 1024))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def create_server(host, port, db_path, *, allow_file_ops=False, enable_discovery=False):
    # Ensure schema is initialized once at server startup instead of on every HTTP request.
    with closing(Store(db_path)) as _:
        pass
    srv = ShareServer((host, port), Handler)
    srv.db = Path(db_path)
    srv.pin = f'{secrets.randbelow(10**8):08}'
    srv.token = secrets.token_hex(32)
    srv.lock = threading.Lock()
    srv.auth_lock = threading.Lock()
    srv.attempts = {}
    srv.allow_file_ops = bool(allow_file_ops)
    srv.beacon = None
    if enable_discovery:
        actual_host, actual_port = srv.server_address
        srv.beacon = LanDiscoveryBeacon(actual_host, actual_port)
        srv.beacon.start()
    return srv


def create_server_preferred(host, db_path, *, preferred_port=DEFAULT_SHARE_PORT, allow_file_ops=False, enable_discovery=True):
    """Try preferred_port first (so phones keep the same address); fall back to OS ephemeral port if busy."""
    pref = int(preferred_port or 0)
    if 1 <= pref <= 65535:
        try:
            return create_server(host, pref, db_path, allow_file_ops=allow_file_ops, enable_discovery=enable_discovery)
        except OSError:
            pass
    return create_server(host, 0, db_path, allow_file_ops=allow_file_ops, enable_discovery=enable_discovery)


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
