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
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import qrcode


def play_page(video_id, name):
    title = html.escape(name)
    dl_url = f'/download/{video_id}?{urlencode(dict(name=name))}'
    return f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{title} · 学迹</title>
<style>
*{{box-sizing:border-box;-webkit-tap-highlight-color:transparent}}
html,body{{margin:0;background:#070d10;color:#eef6f4;font:15px system-ui,-apple-system,sans-serif;min-height:100%}}
.topbar{{display:flex;align-items:center;gap:10px;padding:12px 14px;background:rgba(11,20,24,.92);border-bottom:1px solid rgba(255,255,255,.08);position:sticky;top:0;z-index:5}}
.topbar h1{{margin:0;font-size:15.5px;font-weight:600;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.btn{{border:1px solid rgba(255,255,255,.16);background:rgba(255,255,255,.08);color:#fff;border-radius:18px;padding:7px 12px;font:600 13px system-ui,sans-serif;text-decoration:none;cursor:pointer;display:inline-flex;align-items:center;gap:5px;white-space:nowrap}}
.btn:active{{background:rgba(92,225,198,.25)}}
.btn.accent{{background:#5ce1c6;color:#06251f;border-color:transparent}}
.btn.liked{{background:rgba(255,107,129,.22);border-color:rgba(255,107,129,.65);color:#ff8fa0}}
#stage{{position:relative;width:100%;background:#000;aspect-ratio:16/9;max-height:76vh;overflow:hidden;user-select:none;touch-action:manipulation}}
#stage:fullscreen,#stage:-webkit-full-screen{{width:100vw;height:100vh;max-height:none;aspect-ratio:auto}}
#v{{width:100%;height:100%;display:block;object-fit:contain;background:#000}}
#stage.fill #v{{object-fit:cover}}
.chrome{{position:absolute;inset:0;display:flex;flex-direction:column;justify-content:space-between;pointer-events:none;transition:opacity .2s ease}}
.chrome.hidden{{opacity:0}}
.chrome.hidden *{{pointer-events:none!important}}
.scrim-top{{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:10px 14px 20px;background:linear-gradient(180deg,rgba(5,11,14,.85),transparent);pointer-events:auto}}
.scrim-top .ftitle{{font-size:14px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}}
.center-row{{display:flex;align-items:center;justify-content:center;gap:24px;pointer-events:auto}}
.cbtn{{width:46px;height:46px;border-radius:50%;border:1px solid rgba(255,255,255,.2);background:rgba(12,22,26,.72);color:#fff;font:700 13px system-ui,sans-serif;cursor:pointer;display:grid;place-items:center}}
.cbtn.main{{width:62px;height:62px;font-size:22px;border:2px solid #5ce1c6;background:rgba(14,32,36,.82)}}
.scrim-bot{{padding:18px 12px max(10px,env(safe-area-inset-bottom));background:linear-gradient(0deg,rgba(5,11,14,.92),rgba(5,11,14,.55) 65%,transparent);pointer-events:auto}}
.seek-row{{display:flex;align-items:center;gap:10px;margin-bottom:8px}}
.time{{font:12px ui-monospace,monospace;color:#cfe2de;min-width:42px;text-align:center}}
#seek{{flex:1;accent-color:#5ce1c6;height:4px;cursor:pointer}}
.act-row{{display:flex;align-items:center;gap:6px;flex-wrap:wrap}}
.spacer{{flex:1}}
#hud{{position:absolute;left:50%;top:42%;transform:translate(-50%,-50%);padding:9px 16px;border-radius:14px;background:rgba(10,19,23,.86);border:1px solid rgba(255,255,255,.18);font:600 14px system-ui,sans-serif;color:#fff;pointer-events:none;opacity:0;transition:opacity .16s}}
#hud.show{{opacity:1}}
.panel{{max-width:820px;margin:14px auto;padding:0 14px 28px}}
.card{{background:#0e181d;border:1px solid rgba(255,255,255,.08);border-radius:16px;padding:14px;margin-bottom:12px}}
.card h2{{margin:0 0 10px;font-size:15px;color:#dff2ee}}
.meta{{color:#93aba5;font-size:13px;line-height:1.6}}
.actions{{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}}
.rates{{display:flex;gap:6px;flex-wrap:wrap}}
.rate.active{{background:#5ce1c6;color:#06251f;border-color:transparent}}
.marker-item{{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:10px;background:rgba(255,255,255,.05);margin-top:6px;cursor:pointer}}
.marker-time{{font:700 12.5px ui-monospace,monospace;color:#5ce1c6}}
</style>
<header class="topbar">
  <button class="btn" onclick="history.length>1?history.back():location.href='/'">‹ 返回</button>
  <h1>{title}</h1>
  <a class="btn accent" href="{dl_url}">下载</a>
</header>
<section id="stage">
  <video id="v" playsinline webkit-playsinline preload="metadata" poster="/cover/{video_id}" src="/video/{video_id}"></video>
  <div id="hud"></div>
  <div id="chrome" class="chrome">
    <div class="scrim-top">
      <span class="ftitle">{title}</span>
      <button id="fitBtn" class="btn" type="button">适应</button>
    </div>
    <div class="center-row">
      <button class="cbtn" type="button" onclick="jump(-10)">-10s</button>
      <button id="playBtn" class="cbtn main" type="button" onclick="togglePlay()">▶</button>
      <button class="cbtn" type="button" onclick="jump(10)">+10s</button>
    </div>
    <div class="scrim-bot">
      <div class="seek-row">
        <span id="cur" class="time">00:00</span>
        <input id="seek" type="range" min="0" max="1000" value="0">
        <span id="dur" class="time">00:00</span>
      </div>
      <div class="act-row">
        <button id="miniPlay" class="btn" type="button" onclick="togglePlay()">播放</button>
        <span class="spacer"></span>
        <button id="speedBtn" class="btn" type="button" onclick="cycleSpeed()">1.0×</button>
        <button id="fsBtn" class="btn accent" type="button" onclick="toggleFullscreen()">⛶ 全屏</button>
      </div>
    </div>
  </div>
</section>
<main class="panel">
  <div class="card">
    <h2>播放控制与资料</h2>
    <div id="meta" class="meta">正在读取视频信息…</div>
    <div class="actions">
      <button id="likeBtn" class="btn" type="button" onclick="addLike()">♡ 喜欢</button>
      <button class="btn" type="button" onclick="toggleFullscreen()">⛶ 横屏全屏</button>
      <a class="btn" href="{dl_url}">保存到手机「下载」</a>
    </div>
  </div>
  <div class="card">
    <h2>播放速度</h2>
    <div id="rates" class="rates"></div>
  </div>
  <div id="markerCard" class="card" style="display:none">
    <h2>片段标记</h2>
    <div id="markers"></div>
  </div>
</main>
<script>
const vid={video_id},v=document.getElementById('v'),stage=document.getElementById('stage'),chrome=document.getElementById('chrome'),hud=document.getElementById('hud');
const seek=document.getElementById('seek'),cur=document.getElementById('cur'),dur=document.getElementById('dur'),playBtn=document.getElementById('playBtn'),miniPlay=document.getElementById('miniPlay'),fsBtn=document.getElementById('fsBtn'),fitBtn=document.getElementById('fitBtn'),speedBtn=document.getElementById('speedBtn');
const RATES=[0.5,0.75,1,1.25,1.5,2,3];let rate=1,info=null,dragging=false,hideTimer=null,hudTimer=null,lastTap=0,lastSave=0;
function fmt(s){{s=Math.max(0,Math.floor(s||0));const h=Math.floor(s/3600),m=Math.floor(s%3600/60),sec=s%60;return h?`${{h}}:${{String(m).padStart(2,'0')}}:${{String(sec).padStart(2,'0')}}`:`${{String(m).padStart(2,'0')}}:${{String(sec).padStart(2,'0')}}`}}
function toast(t){{hud.textContent=t;hud.classList.add('show');clearTimeout(hudTimer);hudTimer=setTimeout(()=>hud.classList.remove('show'),950)}}
function showChrome(keep){{chrome.classList.remove('hidden');clearTimeout(hideTimer);if(!keep&&!v.paused&&!dragging)hideTimer=setTimeout(()=>chrome.classList.add('hidden'),4000)}}
function syncPlayUi(){{const p=!v.paused&&!v.ended;playBtn.textContent=v.ended?'↻':p?'❚❚':'▶';miniPlay.textContent=v.ended?'重播':p?'暂停':'播放'}}
function togglePlay(){{if(v.paused||v.ended)v.play().catch(()=>{{}});else v.pause();showChrome()}}
function jump(d){{if(!isFinite(v.duration))return;v.currentTime=Math.max(0,Math.min(v.duration,v.currentTime+d));toast(d>0?`快进 ${{d}} 秒 »`:`« 快退 ${{-d}} 秒`);showChrome()}}
function setRate(r){{rate=r;v.playbackRate=r;speedBtn.textContent=r+'×';renderRates();toast('播放速度 '+r+'×');showChrome()}}
function cycleSpeed(){{setRate(RATES[(RATES.indexOf(rate)+1)%RATES.length])}}
function renderRates(){{const box=document.getElementById('rates');box.replaceChildren();for(const r of RATES){{const b=document.createElement('button');b.type='button';b.className='btn rate'+(r===rate?' active':'');b.textContent=r+'×';b.onclick=()=>setRate(r);box.append(b)}}}}
fitBtn.onclick=()=>{{const fill=stage.classList.toggle('fill');fitBtn.textContent=fill?'铺满':'适应';toast(fill?'铺满全屏（无黑边）':'适应屏幕');showChrome()}};
function isFs(){{return Boolean(document.fullscreenElement||document.webkitFullscreenElement)}}
async function toggleFullscreen(){{try{{if(isFs()){{await (document.exitFullscreen?.()||document.webkitExitFullscreen?.());screen.orientation?.unlock?.()}}else if(stage.requestFullscreen){{await stage.requestFullscreen();screen.orientation?.lock?.('landscape').catch(()=>{{}})}}else if(stage.webkitRequestFullscreen){{stage.webkitRequestFullscreen()}}else if(v.webkitEnterFullscreen){{v.webkitEnterFullscreen()}}}}catch(e){{}}showChrome()}}
document.addEventListener('fullscreenchange',()=>{{const f=isFs();fsBtn.textContent=f?'⤢ 退出':'⛶ 全屏';if(!f)screen.orientation?.unlock?.();showChrome()}});
document.addEventListener('webkitfullscreenchange',()=>{{const f=isFs();fsBtn.textContent=f?'⤢ 退出':'⛶ 全屏'}});
stage.addEventListener('click',e=>{{if(e.target.closest('button,input,a'))return;const now=Date.now(),rect=stage.getBoundingClientRect(),x=(e.clientX-rect.left)/rect.width;if(now-lastTap<280){{lastTap=0;if(x<0.35)jump(-10);else if(x>0.65)jump(10);else togglePlay();return}}lastTap=now;setTimeout(()=>{{if(lastTap===now){{if(chrome.classList.contains('hidden'))showChrome();else if(!v.paused)chrome.classList.add('hidden')}}}},290)}});
seek.addEventListener('input',()=>{{dragging=true;if(isFinite(v.duration))cur.textContent=fmt(v.duration*seek.value/1000)}});
seek.addEventListener('change',()=>{{if(isFinite(v.duration))v.currentTime=v.duration*seek.value/1000;dragging=false;showChrome()}});
v.addEventListener('loadedmetadata',()=>{{dur.textContent=fmt(v.duration);if(info?.progress?.position>0&&info.progress.position<v.duration-2)v.currentTime=info.progress.position}});
v.addEventListener('timeupdate',()=>{{if(!dragging&&isFinite(v.duration)&&v.duration>0){{seek.value=Math.round(v.currentTime/v.duration*1000);cur.textContent=fmt(v.currentTime);dur.textContent=fmt(v.duration)}}if(!v.paused&&Date.now()-lastSave>12000)saveProgress()}});
v.addEventListener('play',()=>{{syncPlayUi();showChrome()}});
v.addEventListener('pause',()=>{{syncPlayUi();showChrome(true);saveProgress()}});
v.addEventListener('ended',()=>{{syncPlayUi();showChrome(true)}});
async function callApi(op,p={{}}){{const r=await fetch('/library',{{method:'POST',headers:{{'Content-Type':'application/json','X-XueJi':'catalog'}},body:JSON.stringify({{...p,op,id:vid}})}});return r.ok?r.json():null}}
function saveProgress(){{if(!info||!isFinite(v.duration)||v.duration<=0)return;lastSave=Date.now();callApi('progress',{{stamp:info.stamp,position:v.currentTime,duration:v.duration}})}}
async function addLike(){{const d=await callApi('like');if(d)applyInfo(d)}}
function applyInfo(d){{info=d;const lb=document.getElementById('likeBtn');lb.textContent=d.favorite>0?`♥ 已喜欢 · ${{d.favorite}}`:'♡ 喜欢';lb.className='btn'+(d.favorite>0?' liked':'');const parts=[(d.size/1048576).toFixed(1)+' MB',d.width?`${{d.width}}×${{d.height}}`:'',d.tags?.length?'标签：'+d.tags.join(' / '):'',d.notes?'笔记：'+d.notes:''].filter(Boolean);document.getElementById('meta').textContent=parts.join('  ·  ')||'已连接电脑资料库';const card=document.getElementById('markerCard'),list=document.getElementById('markers');if(d.markers?.length){{card.style.display='';list.replaceChildren();for(const m of d.markers){{const row=document.createElement('div');row.className='marker-item';row.innerHTML=`<span class="marker-time">${{fmt(m.time)}}</span><span></span>`;row.lastChild.textContent=m.title||'未命名标记';row.onclick=()=>{{v.currentTime=m.time;v.play().catch(()=>{{}});toast('跳转到 '+fmt(m.time))}};list.append(row)}}}}else card.style.display='none'}}
window.addEventListener('pagehide',saveProgress);renderRates();callApi('open').then(d=>{{if(d){{applyInfo(d);if(isFinite(v.duration)&&d.progress?.position>0&&d.progress.position<v.duration-2)v.currentTime=d.progress.position}}}});
</script></html>""".encode()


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
            match = re.fullmatch(r'/(cover|play|video|download)/(\d+)',url.path)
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
            return self.send(200,play_page(i,row[2]))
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
            if kind == 'download':
                self.send_header('Content-Disposition', f"attachment; filename*=UTF-8''{quote(row[2])}")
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
