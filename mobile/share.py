"""Paired local network companion for XueJi Android."""
import html
import json
import sys
from catalog import catalog, Store
import hmac
import ipaddress
import mimetypes
import os
import re
import secrets
import socket
import sqlite3
import threading
import time
import tkinter as tk
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import ttk, messagebox
from urllib.parse import parse_qs, urlencode, urlsplit

import qrcode


def page(title, body):
    return ("""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
    <style>*{box-sizing:border-box}body{margin:24px auto;padding:0 18px;max-width:680px;background:#f7f8fc;color:#19253b;font:17px sans-serif}
    h1{font-size:26px;overflow-wrap:anywhere}a,button{color:#185397}article,form{padding:15px;margin:10px 0;background:white;border-radius:10px}
    article a{display:block;text-decoration:none;overflow-wrap:anywhere}img{width:82px;height:54px;object-fit:cover;float:left;margin-right:12px}
    article{display:flow-root}small{color:#576579}input,button{font:inherit;padding:10px}video{width:100%}</style>"""
            + '<h1>' + html.escape(title) + '</h1>' + body).encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, data, mime='text/html; charset=utf-8', cookie=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if cookie:
            self.send_header('Set-Cookie', 'session=' + cookie + '; HttpOnly; SameSite=Strict; Path=/')
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path == '/library':
            if (not hmac.compare_digest(self.headers.get('Cookie','').encode(), ('session='+self.server.token).encode())
                    or self.headers.get('X-XueJi') != 'catalog' or self.headers.get('Content-Type','').split(';')[0]!='application/json'):
                return self.send_error(403)
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0 < length <= 800000: return self.send_error(413)
                args=json.loads(self.rfile.read(length))
                with self.server.lock, closing(Store(self.server.db)) as store:
                    result=catalog(store,args)
                return self.send(200,json.dumps(result,ensure_ascii=False).encode(),'application/json')
            except Exception as exc:
                return self.send(400,json.dumps({'error':str(exc)},ensure_ascii=False).encode(),'application/json')
        if self.path != '/pair' or not self.headers.get('Content-Length','').isdigit():
            return self.send_error(400)
        length = int(self.headers['Content-Length'])
        if length > 128:
            return self.send_error(413)
        code = parse_qs(self.rfile.read(length).decode('ascii', 'ignore')).get('pin', [''])[0]
        srv = self.server
        with srv.lock:
            now = time.monotonic()
            srv.attempts = [t for t in srv.attempts if now-t < 60]
            if len(srv.attempts) >= 8:
                return self.send(429, page('请稍后再试', '一分钟后重新配对。'))
            if not hmac.compare_digest(code.encode(), srv.pin.encode()):
                srv.attempts.append(now)
                return self.send(403, page('配对码错误', '<a href="/">重新输入</a>'))
        self.send(200, page('已连接学迹', '<a href="/">进入视频库 →</a>'), cookie=srv.token)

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
        if not hmac.compare_digest(self.headers.get('Cookie','').encode(), ('session='+srv.token).encode()):
            return self.send(401, page('连接电脑', '<form method=post action="/pair">电脑上的配对码<br><input name=pin inputmode=numeric required maxlength=8><button>连接</button></form>'))
        url = urlsplit(self.path)
        if url.path=='/':
            return self.send(200,(Path(getattr(sys,'_MEIPASS',Path(__file__).parent))/'library.html').read_bytes())
        with closing(sqlite3.connect(srv.db.as_uri()+'?mode=ro', uri=True)) as db:
            match = re.fullmatch(r'/(cover|play|video)/(\d+)',url.path)
            if not match:
                return self.send_error(404)
            kind,i = match.groups()
            if kind == 'cover':
                row = db.execute('SELECT image FROM thumbnails WHERE video_id=?',(i,)).fetchone()
                return self.send(200,row[0],'image/png') if row else self.send_error(404)
            row = db.execute("""SELECT root,relative_path,v.name FROM videos v JOIN sources s ON s.id=v.source_id
                                WHERE v.id=? AND missing=0""",(i,)).fetchone()
        if not row:
            return self.send_error(404)
        root = Path(row[0]).resolve(strict=True)
        target = (root/row[1]).resolve(strict=True)
        if not target.is_relative_to(root) or not target.is_file():
            return self.send_error(404)
        if kind == 'play':
            return self.send(200,page(row[2],f'<video controls playsinline preload=metadata src="/video/{i}"></video><p><a href="/download/{i}?{urlencode(dict(name=row[2]))}">保存到手机「下载」</a></p>'))
        with target.open('rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            start,end = 0,size-1
            requested = self.headers.get('Range')
            if requested:
                parts = re.fullmatch(r'bytes=(\d*)-(\d*)',requested)
                if parts and any(parts.groups()):
                    a,b = parts.groups()
                    start = int(a) if a else max(0,size-int(b))
                    end = min(int(b),end) if a and b else end
                else:
                    start = size
                if start>end:
                    self.send_response(416)
                    self.send_header('Content-Range',f'bytes */{size}')
                    self.end_headers()
                    return
            self.send_response(206 if requested else 200)
            self.send_header('Accept-Ranges','bytes')
            if requested:
                self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
            self.send_header('Content-Type',mimetypes.guess_type(target.name)[0] or 'application/octet-stream')
            left = end-start+1
            self.send_header('Content-Length',str(left))
            self.end_headers()
            stream.seek(start)
            while left:
                chunk = stream.read(min(left,256*1024))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def main():
    window = tk.Tk()
    window.title('学迹 · 安卓连接')
    frame = ttk.Frame(window,padding=22)
    frame.pack()
    ips = [ip for ip in dict.fromkeys(socket.gethostbyname_ex(socket.gethostname())[2])
           if ipaddress.ip_address(ip).is_private and not ip.startswith('127.')]
    ttk.Label(frame,text='选择与手机同一局域网的电脑地址').pack()
    host = ttk.Combobox(frame,values=ips,state='readonly')
    host.pack(pady=10)
    if ips:
        host.current(0)
    status = ttk.Label(frame,text='手机和电脑连接同一路由器后开启共享。')
    canvas = tk.Canvas(frame,width=225,height=225,highlightthickness=0,bg='white')
    server = None

    def toggle():
        nonlocal server
        if server:
            server.shutdown()
            server.server_close()
            server = None
            canvas.pack_forget()
            status.config(text='共享已关闭')
            button.config(text='开启共享')
            host.config(state='readonly')
            return
        db = Path(os.environ['LOCALAPPDATA'])/'XueJi'/'library.sqlite3'
        if not host.get() or not db.is_file():
            return messagebox.showerror('无法开启','请确认电脑已连入局域网，并已在学迹中添加资料源。')
        try:
            server = ThreadingHTTPServer((host.get(),0),Handler)
        except OSError as exc:
            return messagebox.showerror('无法开启',str(exc))
        server.db,server.pin,server.token = db,f'{secrets.randbelow(10**8):08}',secrets.token_hex(32)
        server.lock,server.attempts = threading.Lock(),[]
        address = '%s:%s'%server.server_address
        qr = qrcode.QRCode(border=3)
        qr.add_data(f'xueji://connect?addr={address}&pin={server.pin}')
        qr.make()
        matrix = qr.get_matrix()
        scale = 225//len(matrix)
        canvas.delete('all')
        for y,line in enumerate(matrix):
            for x,on in enumerate(line):
                if on:
                    canvas.create_rectangle(x*scale,y*scale,(x+1)*scale,(y+1)*scale,fill='black',outline='')
        canvas.pack()
        status.config(text=f'地址  {address}\n配对码  {server.pin}\n用系统相机扫码，或在 App 中输入地址和配对码。')
        host.config(state='disabled')
        button.config(text='停止共享')
        threading.Thread(target=server.serve_forever,daemon=True).start()

    button = ttk.Button(frame,text='开启共享',command=toggle)
    button.pack()
    status.pack(pady=12)
    window.mainloop()


if __name__ == '__main__':
    main()
