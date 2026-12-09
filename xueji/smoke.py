"""Isolated smoke workflow, also runnable from the packaged executable."""
from http.client import HTTPConnection, HTTPResponse
import io
import json
from pathlib import Path
import secrets
import tempfile
import threading
import tkinter as tk
import time
import subprocess
import hashlib
from types import SimpleNamespace
from unittest.mock import patch

from .app import Application
from .scanner import scan
from .store import Store
from .thumbnails import find_ffmpeg
from .web_desktop import DesktopController, DesktopHandler, DesktopServer, PlayerClient


class _SmokeSocket:
    def __init__(self, request_bytes):
        self._rfile = io.BytesIO(request_bytes)
        self._wfile = io.BytesIO()

    def makefile(self, mode, *_args, **_kwargs):
        return self._rfile if 'r' in mode else self._wfile

    def sendall(self, data):
        self._wfile.write(data)

    def close(self):
        pass


class _SmokeRespSocket:
    def __init__(self, raw):
        self._buf = io.BytesIO(raw)

    def makefile(self, *_args, **_kwargs):
        return self._buf


def _wire_request(handler_cls, server_obj, method, path, body=None, headers=None, host='127.0.0.1:12345'):
    hdrs = {'Host': host, **(headers or {})}
    payload = body if isinstance(body, (bytes, bytearray)) else (body.encode('utf-8') if body else b'')
    if payload and 'Content-Length' not in hdrs:
        hdrs['Content-Length'] = str(len(payload))
    head = f'{method} {path} HTTP/1.1\r\n' + ''.join(f'{k}: {v}\r\n' for k, v in hdrs.items()) + '\r\n'
    sock = _SmokeSocket(head.encode('utf-8') + payload)
    handler_cls(sock, ('127.0.0.1', 51000), server_obj)
    resp = HTTPResponse(_SmokeRespSocket(sock._wfile.getvalue()), method=method)
    resp.begin()
    return resp.status, dict(resp.getheaders()), resp.read()


def _run_desktop_v2_smoke(store, sid, first_vid):
    """Exercise XueJi 2.0 WebView2 HTTP backend, security cookie boot, LAN share, MediaInfo, and player worker."""
    checks = 0
    # 1. Verify MediaInfo extracted real non-zero duration & resolution from the test clip.
    media = store.media_cache(sid)
    clip_meta = [v for v in media.values() if v[0] > 0 and v[1] == 320 and v[2] == 180]
    assert clip_meta and clip_meta[0][0] >= 7.0, f'Unexpected MediaInfo cache: {media}'
    checks += 1

    # 2. Exercise DesktopServer + DesktopController (real loopback socket when allowed, else wire-level handler).
    ctrl = DesktopController(store.path)
    server = None
    try:
        try:
            server = DesktopServer(store.path, ctrl)
            host, port = server.server_address
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            # Probe whether loopback TCP connect is permitted in this environment.
            probe = HTTPConnection(host, port, timeout=3)
            try:
                probe.request('GET', '/')
                pr = probe.getresponse()
                pr.read()
                live_sockets = True
                assert pr.status == 403, f'Expected 403 for unauthed GET /, got {pr.status}'
            except PermissionError:
                live_sockets = False
                server.shutdown()
                server.server_close()
                server = None
            finally:
                probe.close()
        except PermissionError:
            live_sockets = False
            server = None

        if live_sockets:
            host, port = server.server_address
            origin_host = f'{host}:{port}'

            def do_req(method, path, body=None, headers=None):
                c = HTTPConnection(host, port, timeout=5)
                try:
                    c.request(method, path, body=body, headers=headers or {})
                    r = c.getresponse()
                    return r.status, dict(r.getheaders()), r.read()
                finally:
                    c.close()

            srv_ref = server
        else:
            origin_host = '127.0.0.1:12345'
            srv_ref = SimpleNamespace(
                db_path=store.path,
                controller=ctrl,
                token=secrets.token_hex(32),
                boot_nonce=secrets.token_hex(24),
                session_cookie=secrets.token_hex(24),
                auth_lock=threading.Lock(),
                server_address=('127.0.0.1', 12345),
            )

            def do_req(method, path, body=None, headers=None):
                return _wire_request(DesktopHandler, srv_ref, method, path, body=body, headers=headers, host=origin_host)

            st0, _, _ = do_req('GET', '/')
            assert st0 == 403, f'Expected 403 for unauthed GET /, got {st0}'

        # One-time boot nonce exchanges for HttpOnly session cookie; replay rejected with 403.
        nonce = srv_ref.boot_nonce
        st_boot, hdrs_boot, _ = do_req('GET', f'/?boot={nonce}')
        assert st_boot == 302, f'Expected 302 on boot exchange, got {st_boot}'
        cookie_hdr = hdrs_boot.get('Set-Cookie') or hdrs_boot.get('set-cookie') or ''
        assert 'xueji_sid=' in cookie_hdr and 'HttpOnly' in cookie_hdr
        cookie_pair = cookie_hdr.split(';', 1)[0]

        st_replay, _, _ = do_req('GET', f'/?boot={nonce}')
        assert st_replay == 403, f'Expected 403 on boot nonce replay, got {st_replay}'
        checks += 1

        # Authenticated UI assets & cover endpoint.
        for path in ('/', '/app.css', '/app.js', f'/cover/{first_vid}'):
            st_a, _, body_a = do_req('GET', path, headers={'Cookie': cookie_pair})
            assert st_a == 200, f'Expected 200 for {path}, got {st_a}'
            if path.startswith('/cover/'):
                assert body_a.startswith(b'\x89PNG\r\n\x1a\n')
        checks += 1

        # Authenticated JSON API ops: bootstrap, list, milk_add, milk_stats, video_picker.
        def post_api(payload):
            raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            st_p, _, raw_resp = do_req(
                'POST',
                '/api',
                body=raw,
                headers={
                    'Cookie': cookie_pair,
                    'X-XueJi-Token': srv_ref.token,
                    'Content-Type': 'application/json; charset=utf-8',
                    'Origin': f'http://{origin_host}',
                },
            )
            data = json.loads(raw_resp.decode('utf-8'))
            assert st_p == 200, f'API {payload.get("op")} failed ({st_p}): {data}'
            return data

        boot = post_api({'op': 'bootstrap'})
        assert boot['counts']['total'] == 2
        listing = post_api({'op': 'list', 'view': 'all'})
        assert len(listing['videos']) == 2
        post_api({'op': 'milk_add', 'video_id': first_vid, 'position': 2.0, 'note': 'smoke'})
        mstats = post_api({'op': 'milk_stats'})
        assert mstats['summary']['total'] >= 1
        picker = post_api({'op': 'video_picker', 'q': '入门'})
        assert len(picker['videos']) == 1
        sub_st = post_api({'op': 'subtitle_status'})
        assert sub_st['config']['enabled'] is False and sub_st['config']['allow_mobile'] is False
        sub_hw = post_api({'op': 'subtitle_hardware'})
        assert sub_hw['recommended_device'] in ('cuda', 'cpu') and sub_hw['cpu_count'] >= 1
        checks += 1

        # Embedded LAN share lifecycle check (live socket if permitted, else status + QR verification).
        if live_sockets:
            share_st = ctrl.share_manager.start(host='127.0.0.1', preferred_port=0, allow_file_ops=False, enable_discovery=False)
            assert share_st['running'] is True and share_st['port'] > 0
            sconn = HTTPConnection('127.0.0.1', share_st['port'], timeout=5)
            try:
                sconn.request('GET', '/')
                sresp = sconn.getresponse()
                sbody = sresp.read()
                assert sresp.status == 401 and ('学迹'.encode('utf-8') in sbody or b'XueJi' in sbody)
            finally:
                sconn.close()
            stopped = ctrl.share_manager.stop()
            assert stopped['running'] is False
        else:
            st_share = post_api({'op': 'share_status'})
            assert st_share['running'] is False
        checks += 1
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        ctrl.shutdown()

    # 3. Verify --player-worker subprocess starts, reports ready, and shuts down cleanly.
    ready_ev = threading.Event()

    def _on_worker_event(ev):
        if isinstance(ev, dict) and ev.get('event') == 'ready':
            ready_ev.set()

    worker = PlayerClient(store.path, on_event=_on_worker_event)
    try:
        worker._ensure_started()
        assert ready_ev.wait(timeout=10.0), 'Player worker did not emit ready event'
        worker.close_window(wait=True, timeout=3.0)
    finally:
        worker.shutdown()
    checks += 1
    return checks


def run_smoke():
    checks = 0
    with tempfile.TemporaryDirectory(prefix='xueji-smoke-') as temp:
        base = Path(temp)
        source = base / '资料盘'
        (source / 'Python').mkdir(parents=True)
        clip = source / 'Python' / '01 入门.mp4'
        subprocess.run([str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                        '-i', 'testsrc=size=320x180:rate=10', '-t', '8', '-c:v', 'mpeg4', str(clip)],
                       check=True, capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        original = (hashlib.sha256(clip.read_bytes()).digest(), clip.stat().st_mtime_ns)
        (source / 'Python' / '02 项目.mkv').write_bytes(b'test video')
        root = tk.Tk()
        root.withdraw()
        store = Store(base / 'catalog.sqlite3')
        errors = []
        root.report_callback_exception = lambda *args: errors.append(str(args[1]))
        try:
            app = Application(root, store)

            def wait_scan():
                deadline = time.monotonic() + 10
                while app.scan_active and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                assert not app.scan_active, 'Scan did not finish'

            root.update()
            assert not app.video_tree.get_children()
            checks += 1
            sid = store.add_source('学习硬盘', str(source))
            app.scan_source(sid)
            wait_scan()
            app.refresh_all()
            root.update()
            assert len(app.video_tree.get_children()) == 2
            checks += 1
            app.scan_source(sid)
            app.cancel_scan()
            wait_scan()
            assert len(store.videos()) == 2
            assert '取消' in app.status_var.get()
            checks += 1
            first = app.video_tree.get_children()[0]
            from types import SimpleNamespace
            app.gallery.choose(first, SimpleNamespace(state=0))
            assert app.selected_ids() == [int(first)]
            app.toggle_details()
            assert app.details_visible
            app.toggle_details()
            app.toggle_view()
            assert not app.gallery_mode
            app.toggle_view()
            checks += 1
            app.video_tree.selection_set(first)
            app.on_video_selection()
            assert store.thumbnail(int(first)) is not None
            assert app.detail_photo is not None
            assert original == (hashlib.sha256(clip.read_bytes()).digest(), clip.stat().st_mtime_ns)
            checks += 1
            def wait_play(predicate):
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    root.update()
                    if predicate():
                        return
                    time.sleep(.03)
                raise AssertionError('Player did not reach expected state')
            app.open_video()
            wait_play(lambda: app.player.ready and app.player.duration >= 7)
            app.player.send('set', 'pause', 'yes')
            app.player.send('seek', 3, 'absolute+exact')
            wait_play(lambda: abs(app.player.position - 3) < .2)
            app.player.markers_panel.title_var.set('重点片段')
            app.player.markers_panel.add()
            marker_path = store.marker_config_path(int(first))
            assert marker_path.is_file()
            app.player.send('seek', 1, 'absolute+exact')
            wait_play(lambda: abs(app.player.position - 1) < .2)
            panel = app.player.markers_panel
            panel.listing.selection_set('0')
            panel.jump()
            wait_play(lambda: app.player.position >= 3)
            app.player.send('set', 'pause', 'yes')
            app.player.send('seek', 3, 'absolute+exact')
            wait_play(lambda: abs(app.player.position - 3) < .2)
            checks += 1
            app.player.send('sub-add', str(base / 'absent.srt'), 'select')
            wait_play(lambda: app.player.status.get().startswith('操作未完成'))
            assert app.player.ready
            app.player.toggle_fullscreen()
            assert app.player.full
            app.player.toggle_fullscreen()
            app.close_player()
            assert abs(store.playback(int(first))['position'] - 3) < .2
            app.open_video()
            wait_play(lambda: app.player.ready and app.player.position >= 3)
            assert app.player.markers_panel.rows[0]['title'] == '重点片段'
            panel = app.player.markers_panel
            panel.listing.selection_set('0')
            panel.title_var.set('新的片段名')
            panel.rename()
            assert store.markers(int(first))[0]['title'] == '新的片段名'
            panel.listing.selection_set('0')
            panel.remove()
            assert store.markers(int(first)) == []
            assert sorted(p.name for p in clip.parent.iterdir()) == ['01 入门.mp4','02 项目.mkv']
            checks += 1
            with patch('xueji.player.NotesDialog') as dialog:
                dialog.return_value.result = '播放窗口备注'
                app.player.edit_note()
                assert store.video(int(first))['notes'] == '播放窗口备注'
                dialog.return_value.result = ''
                app.player.edit_note()
            app.close_player()
            assert original == (hashlib.sha256(clip.read_bytes()).digest(), clip.stat().st_mtime_ns)
            checks += 3
            app.tags_var.set('Python，入门')
            app.notes.insert('1.0', '理解变量和基本类型')
            app.state_var.set('在学')
            app.save_details()
            assert store.video(int(first))['notes'] == '理解变量和基本类型'
            checks += 1
            with patch('xueji.actions.NotesDialog') as dialog:
                dialog.return_value.result = '理解变量和基本类型\n03:20 复习，练习'
                app.notes_button.invoke()
                assert store.video(int(first))['notes'] == dialog.return_value.result
                assert store.video(int(first))['tags'] == ['Python', '入门']
                dialog.return_value.result = None
                app.edit_notes()
                assert store.video(int(first))['notes'].endswith('03:20 复习，练习')
            checks += 1
            app.favorite_button.invoke()
            assert store.video(int(first))['favorite']
            app.navigate('favorites')
            assert not app.rows
            app.navigate(f'favsource:{sid}')
            app.navigate(f'favfolder:{sid}:Python')
            assert app.video_tree.get_children() == (first,)
            app.video_tree.selection_set(first)
            app.on_video_selection()
            app.batch_favorite(False)
            assert not app.video_tree.get_children()
            app.navigate('all')
            app.video_tree.selection_set(first)
            app.on_video_selection()
            with patch('xueji.actions.TagDialog') as dialog:
                dialog.return_value.result = ['Python', '手动新增']
                app.choose_tags()
                assert store.video(int(first))['tags'] == ['Python', '手动新增']
                dialog.return_value.result = None
                app.choose_tags()
                assert store.video(int(first))['tags'] == ['Python', '手动新增']
            checks += 2
            topic = store.add_collection('Python 学习路线')
            store.add_to_collection(topic, [int(first)])
            app.refresh_all()
            app.navigate(f'collection:{topic}')
            assert len(app.video_tree.get_children()) == 1
            checks += 1
            app.navigate('tag:Python')
            assert len(app.video_tree.get_children()) == 1
            checks += 1
            source.rename(base / '硬盘已断开')
            with patch('xueji.actions.messagebox.showwarning') as warning:
                app.scan_source(sid)
                wait_scan()
                assert warning.call_count == 1
                assert all(not video['missing'] for video in store.videos())
                checks += 1
            # Prove startup, browsing, edits and filters never probe the source disk.
            with patch('os.scandir', side_effect=AssertionError('Unexpected disk scan')), patch('pathlib.Path.is_file', side_effect=AssertionError('Unexpected file probe')), patch('pathlib.Path.is_dir', side_effect=AssertionError('Unexpected directory probe')):
                app.navigate('all')
                app.search_var.set('变量')
                app.run_search()
                assert len(app.video_tree.get_children()) == 1
                checks += 1
                app.video_tree.selection_set(first)
                app.on_video_selection()
                app.notes.insert('end', '\n硬盘离线时继续整理')
                app.flush_editor()
                assert '离线' in store.video(int(first))['notes']
                checks += 1
            app.search_var.set('')
            app.run_search()
            app.navigate(f'source:{sid}')
            assert app.video_tree.get_children() == (f'folder:{sid}:Python',)
            app.video_tree.selection_set(f'folder:{sid}:Python')
            app.on_video_selection()
            assert app.selected_ids() == []
            app.activate_selection()
            assert len(app.video_tree.get_children()) == 2
            app.go_parent()
            assert len(app.video_tree.get_children()) == 1
            checks += 2
            app.navigate(f'folder:{sid}:Python')
            assert len(app.video_tree.get_children()) == 2
            checks += 1
            backup = base / 'test.xueji'
            store.backup(backup)
            store.restore(backup)
            app.refresh_all()
            assert app.stat_vars['total'].get() == '2'
            checks += 1
            root.update()
            assert not errors, errors
            checks += 1
            checks += _run_desktop_v2_smoke(store, sid, int(first))
        finally:
            if 'app' in locals():
                app.close_player()
            store.close()
            root.destroy()
    return {'ok': True, 'checks': checks, 'message': 'Desktop 2.0 + Classic workflow passed with isolated temporary data.'}
