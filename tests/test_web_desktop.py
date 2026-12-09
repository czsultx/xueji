"""Tests for the WebView2 desktop server/API, dark-cinema player widgets, and redesigned mobile UI."""
from datetime import datetime
import http.client
import io
import json
from pathlib import Path
import re
import secrets
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest

from unittest.mock import patch

from tools.make_icon import png
from xueji.dialogs import IntegerDialog, MilkDialog, NotesDialog, TagDialog
from xueji.player import CinemaSlider, _configure_player_styles
from xueji.scanner import ScanEntry
from xueji.store import Store
from xueji.web_desktop import DesktopController, DesktopHandler

ROOT = Path(__file__).resolve().parents[1]


def _sample_thumb():
    return png(256, 144, bytes([60, 90, 210, 255]) * (256 * 144))


class _FakeSocket:
    def __init__(self, request_bytes):
        self._rfile = io.BytesIO(request_bytes)
        self._wfile = io.BytesIO()

    def makefile(self, mode, *_args, **_kwargs):
        return self._rfile if 'r' in mode else self._wfile

    def sendall(self, data):
        self._wfile.write(data)

    def close(self):
        pass

    def response_bytes(self):
        return self._wfile.getvalue()


class _FakeRespSocket:
    def __init__(self, raw):
        self._buf = io.BytesIO(raw)

    def makefile(self, *_args, **_kwargs):
        return self._buf


class WebDesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.src = self.base / 'media'
        (self.src / 'Unit1').mkdir(parents=True)
        self.clip1 = self.src / 'Unit1' / 'intro.mp4'
        self.clip2 = self.src / 'Unit1' / 'intro_hd.mp4'
        self.clip1.write_bytes(b'12345')
        self.clip2.write_bytes(b'1234567890')
        self.db_path = self.base / 'library.sqlite3'
        store = Store(self.db_path)
        try:
            self.sid = store.add_source('课程盘', str(self.src))
            st1, st2 = self.clip1.stat(), self.clip2.stat()
            store.apply_scan(self.sid, [
                ScanEntry('Unit1/intro.mp4', st1.st_size, st1.st_mtime, 180.0, 1280, 720),
                ScanEntry('Unit1/intro_hd.mp4', st2.st_size, st2.st_mtime, 180.0, 1920, 1080),
            ])
            vids = {v['name']: v for v in store.videos()}
            self.vid1 = vids['intro.mp4']['id']
            self.vid2 = vids['intro_hd.mp4']['id']
            store.set_thumbnail(vids['intro.mp4'], _sample_thumb())
        finally:
            store.close()
        self.controller = DesktopController(self.db_path)
        self.server = SimpleNamespace(
            db_path=self.db_path,
            controller=self.controller,
            token=secrets.token_hex(32),
        )

    def tearDown(self):
        self.controller.shutdown()
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        hdrs = {'Host': '127.0.0.1:12345', **(headers or {})}
        payload = body if isinstance(body, (bytes, bytearray)) else (body.encode('utf-8') if body else b'')
        if payload and 'Content-Length' not in hdrs:
            hdrs['Content-Length'] = str(len(payload))
        head = f'{method} {path} HTTP/1.1\r\n' + ''.join(f'{k}: {v}\r\n' for k, v in hdrs.items()) + '\r\n'
        sock = _FakeSocket(head.encode('utf-8') + payload)
        DesktopHandler(sock, ('127.0.0.1', 51000), self.server)
        resp = http.client.HTTPResponse(_FakeRespSocket(sock.response_bytes()), method=method)
        resp.begin()
        return resp.status, dict(resp.getheaders()), resp.read()

    def api(self, op, payload=None, *, token=None):
        hdrs = {
            'Content-Type': 'application/json',
            'X-XueJi-Token': self.server.token if token is None else token,
        }
        body = json.dumps({'op': op, **(payload or {})}).encode('utf-8')
        status, _, data = self.request('POST', '/api', body, hdrs)
        return status, json.loads(data.decode('utf-8'))

    def test_assets_token_guard_and_cover_etag(self):
        status, _, html = self.request('GET', '/')
        self.assertEqual(status, 200)
        text = html.decode('utf-8')
        self.assertIn(self.server.token, text)
        self.assertIn('data-theme="light"', text)

        status, _, css = self.request('GET', '/app.css')
        self.assertEqual(status, 200)
        self.assertIn('--accent:', css.decode('utf-8'))

        status, _, js = self.request('GET', '/app.js')
        self.assertEqual(status, 200)
        self.assertIn('onNativeEvent', js.decode('utf-8'))

        # Missing or wrong token must be rejected with 403
        status, _ = self.api('bootstrap', token='wrong')
        self.assertEqual(status, 403)

        # Cover streaming supports ETag and 304
        status, hdrs, body = self.request('GET', f'/cover/{self.vid1}')
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b'\x89PNG\r\n\x1a\n'))
        etag = hdrs.get('ETag')
        self.assertTrue(etag)
        status, _, empty = self.request('GET', f'/cover/{self.vid1}', headers={'If-None-Match': etag})
        self.assertEqual(status, 304)
        self.assertEqual(empty, b'')

    def test_catalog_milk_heatmap_collections_and_duplicates_api(self):
        status, boot = self.api('bootstrap')
        self.assertEqual(status, 200)
        self.assertEqual(len(boot['sources']), 1)
        self.assertEqual(boot['counts']['total'], 2)

        # Add milk log and check list + milk_stats daily heatmap
        today = datetime.now().strftime('%Y-%m-%d')
        status, mk = self.api('milk_add', {
            'video_id': self.vid1, 'position': 75.5, 'note': '桌面端打卡',
        })
        self.assertEqual(status, 200)
        self.assertEqual(mk['video_milk']['year'], 1)
        log_id = mk['entry']['id']

        status, listed = self.api('list', {'source_id': self.sid, 'folder': 'Unit1'})
        self.assertEqual(status, 200)
        by_id = {v['id']: v for v in listed['videos']}
        self.assertEqual(by_id[self.vid1]['milk_year'], 1)
        self.assertTrue(by_id[self.vid1]['has_thumb'])

        status, stats = self.api('milk_stats', {'year': datetime.now().year})
        self.assertEqual(status, 200)
        self.assertEqual(stats['summary']['total'], 1)
        self.assertEqual(stats['daily'].get(today), 1)
        self.assertEqual(len(stats['timeline']), 1)
        self.assertEqual(stats['videos'][0]['video_id'], self.vid1)

        # Edit video, collections, duplicates, prefs
        status, detail = self.api('video_edit', {
            'id': self.vid1, 'tags': ['精选', '复习'], 'notes': '重点回顾', 'state': '在学',
        })
        self.assertEqual(status, 200)
        self.assertEqual(detail['state'], '在学')
        self.assertEqual(detail['tags'], ['精选', '复习'])

        status, col = self.api('collection_new', {'name': '年度必看'})
        self.assertEqual(status, 200)
        status, _ = self.api('collection_add', {'collection_id': col['id'], 'ids': [self.vid1, self.vid2]})
        self.assertEqual(status, 200)

        status, dups = self.api('duplicates_scan', {'precision': 'seconds', 'same_resolution': True, 'all': True})
        self.assertEqual(status, 200)
        self.assertEqual(len(dups['groups']), 1)
        self.assertEqual(len(dups['groups'][0]), 2)

        status, saved = self.api('save_prefs', {'prefs': {'theme': 'light'}})
        self.assertEqual(status, 200)
        self.assertEqual(saved['prefs']['theme'], 'light')

        status, _ = self.api('milk_delete', {'log_id': log_id})
        self.assertEqual(status, 200)

    def test_mobile_ui_has_no_browser_prompt_confirm_alert_and_supports_milk(self):
        html = (ROOT / 'mobile' / 'library.html').read_text(encoding='utf-8')
        self.assertIn('data-theme="light"', html)
        self.assertIn('data-tab="milk"', html)
        self.assertIn('XueJiAndroid', html)
        self.assertIn('continue_watching', html)
        self.assertIn('SORT_OPTIONS', html)
        self.assertIsNone(re.search(r'\b(prompt|confirm|alert)\s*\(', html))

        js = (ROOT / 'xueji' / 'desktop_ui' / 'app.js').read_text(encoding='utf-8')
        self.assertIn('IntersectionObserver', js)
        self.assertIn('collection_reorder', js)
        self.assertIn('share_start', js)
        self.assertIn('set_theme', js)

    def test_continue_watching_collection_reorder_milk_backfill_and_share_lifecycle(self):
        # Record playback progress on vid1 (in progress) and vid2 (finished)
        store = Store(self.db_path)
        try:
            v1 = store.video(self.vid1)
            v2 = store.video(self.vid2)
            store.save_playback(v1, 45.0, 180.0)
            store.save_playback(v2, 179.0, 180.0)
        finally:
            store.close()

        status, boot = self.api('bootstrap')
        self.assertEqual(status, 200)
        self.assertEqual(boot['version'], '2.0.0')
        self.assertEqual(boot['counts']['continue_watching'], 1)

        status, cw = self.api('list', {'continue_watching': True})
        self.assertEqual(status, 200)
        self.assertEqual([v['id'] for v in cw['videos']], [self.vid1])
        self.assertAlmostEqual(cw['videos'][0]['play_position'], 45.0)
        self.assertAlmostEqual(cw['videos'][0]['play_ratio'], 0.25)

        # Collection atomic reorder
        status, col = self.api('collection_new', {'name': '排序测试'})
        self.assertEqual(status, 200)
        self.api('collection_add', {'collection_id': col['id'], 'ids': [self.vid1, self.vid2]})
        status, _ = self.api('collection_reorder', {'collection_id': col['id'], 'ids': [self.vid2, self.vid1]})
        self.assertEqual(status, 200)
        status, col_list = self.api('list', {'collection_id': col['id']})
        self.assertEqual([v['id'] for v in col_list['videos']], [self.vid2, self.vid1])

        # Milk historical backfill + timestamp edit
        status, mk = self.api('milk_add', {
            'video_id': self.vid1, 'position': 12.0, 'note': '补记测试', 'recorded_at': '2025-11-11T21:30',
        })
        self.assertEqual(status, 200)
        self.assertEqual(mk['entry']['recorded_at'], '2025-11-11T21:30:00')
        status, _ = self.api('milk_update', {
            'log_id': mk['entry']['id'], 'note': '已改期', 'recorded_at': '2025-11-12T22:15',
        })
        self.assertEqual(status, 200)
        status, stats = self.api('milk_stats', {'year': 2025})
        self.assertEqual(stats['timeline'][0]['recorded_at'], '2025-11-12T22:15:00')
        self.assertEqual(stats['timeline'][0]['note'], '已改期')

        # Embedded LAN share status + QR SVG + discovery payload never leaks PIN
        status, st = self.api('share_status')
        self.assertEqual(status, 200)
        self.assertFalse(st['running'])
        import sys
        if str(ROOT / 'mobile') not in sys.path:
            sys.path.insert(0, str(ROOT / 'mobile'))
        import share
        svg = share.make_qr_svg('xueji://connect?addr=192.168.1.10:8080&pin=12345678')
        self.assertTrue(svg.startswith('<svg'))
        beacon = share.LanDiscoveryBeacon('192.168.1.10', 8080, name='HomePC')
        payload = json.loads(beacon.payload_bytes().decode('utf-8'))
        self.assertEqual(payload['app'], 'xueji')
        self.assertEqual(payload['host'], '192.168.1.10')
        self.assertEqual(payload['port'], 8080)
        self.assertNotIn('pin', payload)

    def test_dark_player_dialogs_and_milk_backfill_dialog(self):
        root = tk.Tk()
        root.withdraw()
        try:
            _configure_player_styles(root)
            dark_parent = tk.Toplevel(root)
            dark_parent.withdraw()
            dark_parent.is_dark_theme = True
            with patch('xueji.dialogs.Form.finish'):
                dlg = MilkDialog(dark_parent, 'clip.mp4', position=30.0)
            self.assertTrue(dlg.dark)
            dlg.time_var.set('2025-05-01 20:15')
            dlg.note_var.set('深色弹窗补记')
            dlg.submit()
            self.assertEqual(dlg.result, '深色弹窗补记')
            self.assertEqual(dlg.recorded_at, '2025-05-01T20:15:00')

            with patch('xueji.dialogs.Form.finish'):
                nd = NotesDialog(dark_parent, 'clip.mp4', initial='abc')
            self.assertTrue(nd.dark)
            nd.destroy()

            with patch('xueji.dialogs.Form.finish'):
                td = TagDialog(dark_parent, ['Python'], initial=['Python'])
            self.assertTrue(td.dark)
            td.destroy()

            with patch('xueji.dialogs.Form.finish'):
                idlg = IntegerDialog(dark_parent, '次数', '输入', initial=3)
            self.assertTrue(idlg.dark)
            idlg.value.set('7')
            idlg.submit()
            self.assertEqual(idlg.result, 7)
            dark_parent.destroy()
        finally:
            root.destroy()

    def test_cinema_slider_widget_updates_and_markers(self):
        from xueji.web_desktop import DesktopBridge
        root = tk.Tk()
        root.withdraw()
        try:
            slider = CinemaSlider(root, maximum=120.0, value=30.0)
            slider.set_max(240.0)
            slider.set_value(90.0)
            slider.set_markers([0.25, 0.5, 0.75])
            self.assertEqual(len(slider._markers), 3)
        finally:
            root.destroy()
        self.assertIsNotNone(DesktopBridge)

    def test_security_guards_boot_nonce_host_origin_and_content_type(self):
        import threading
        self.server.boot_nonce = secrets.token_hex(24)
        self.server.session_cookie = secrets.token_hex(24)
        self.server.auth_lock = threading.Lock()
        self.server.server_address = ('127.0.0.1', 12345)

        # Bad Host rejected (DNS rebinding guard)
        st, _, _ = self.request('GET', '/', headers={'Host': 'evil.com:12345'})
        self.assertEqual(st, 403)

        # Unauthenticated GET / rejected
        st, _, _ = self.request('GET', '/')
        self.assertEqual(st, 403)

        # One-time boot nonce exchanges for HttpOnly SameSite=Strict cookie; replay rejected
        nonce = self.server.boot_nonce
        st, hdrs, _ = self.request('GET', f'/?boot={nonce}')
        self.assertEqual(st, 302)
        sc = hdrs.get('Set-Cookie', '')
        self.assertIn('xueji_sid=', sc)
        self.assertIn('HttpOnly', sc)
        self.assertIn('SameSite=Strict', sc)
        cookie_hdr = sc.split(';', 1)[0]

        st_replay, _, _ = self.request('GET', f'/?boot={nonce}')
        self.assertEqual(st_replay, 403)

        # Authenticated GET / returns security headers
        st, hdrs, _ = self.request('GET', '/', headers={'Cookie': cookie_hdr})
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get('X-Frame-Options'), 'DENY')
        self.assertIn("default-src 'self'", hdrs.get('Content-Security-Policy', ''))

        # Cross-origin Origin / Sec-Fetch-Site rejected on POST /api
        base_hdrs = {
            'Cookie': cookie_hdr,
            'X-XueJi-Token': self.server.token,
            'Content-Type': 'application/json',
        }
        st, _, _ = self.request('POST', '/api', b'{"op":"bootstrap"}', {**base_hdrs, 'Origin': 'https://evil.test'})
        self.assertEqual(st, 403)
        st, _, _ = self.request('POST', '/api', b'{"op":"bootstrap"}', {**base_hdrs, 'Sec-Fetch-Site': 'cross-site'})
        self.assertEqual(st, 403)

        # Non-JSON Content-Type rejected with 415
        st, _, _ = self.request('POST', '/api', b'{"op":"bootstrap"}', {**base_hdrs, 'Content-Type': 'text/plain'})
        self.assertEqual(st, 415)

        # Malformed JSON and missing required key -> 400
        st, _, _ = self.request('POST', '/api', b'{bad-json', base_hdrs)
        self.assertEqual(st, 400)
        st, _, _ = self.request('POST', '/api', b'{"op":"video_detail"}', base_hdrs)
        self.assertEqual(st, 400)

    def test_copy_paths_traversal_batch_ops_favorite_tree_and_partial_errors(self):
        # copy_paths must reject directory traversal and absolute paths
        for bad in ('../secret.mp4', 'Unit1/../../etc/passwd', str(self.base / 'outside.mp4')):
            st, err = self.api('copy_paths', {'source_id': self.sid, 'folders': [bad]})
            self.assertEqual(st, 400, bad)
            self.assertIn('error', err)

        # share_start must reject arbitrary non-LAN IP
        st, err = self.api('share_start', {'host': '8.8.8.8'})
        self.assertEqual(st, 400)
        self.assertIn('error', err)

        # batch_tags replace, batch_favorite like/unlike, folder_pin, folder_open, video_picker
        st, _ = self.api('batch_tags', {'ids': [self.vid1, self.vid2], 'tags': ['A', 'B'], 'replace': True})
        self.assertEqual(st, 200)
        st, d1 = self.api('video_detail', {'id': self.vid1})
        self.assertEqual(d1['tags'], ['A', 'B'])

        st, _ = self.api('batch_favorite', {'ids': [self.vid1], 'add': True})
        self.assertEqual(st, 200)
        st, ft_root = self.api('list', {'favorite': True, 'favorite_tree': True})
        self.assertEqual(st, 200)
        self.assertTrue(ft_root['favorite_tree'])
        self.assertEqual(len(ft_root['folders']), 1)
        st, ft_src = self.api('list', {'favorite': True, 'favorite_tree': True, 'source_id': self.sid})
        self.assertEqual([f['name'] for f in ft_src['folders']], ['Unit1'])
        st, ft_leaf = self.api('list', {'favorite': True, 'favorite_tree': True, 'source_id': self.sid, 'folder': 'Unit1'})
        self.assertEqual([v['id'] for v in ft_leaf['videos']], [self.vid1])

        st, _ = self.api('batch_favorite', {'ids': [self.vid1], 'add': False})
        self.assertEqual(st, 200)
        st, _ = self.api('folder_pin', {'source_id': self.sid, 'folder': 'Unit1', 'value': True})
        self.assertEqual(st, 200)
        st, _ = self.api('folder_open', {'source_id': self.sid, 'folder': 'Unit1'})
        self.assertEqual(st, 200)

        st, picker = self.api('video_picker', {'q': 'hd'})
        self.assertEqual(st, 200)
        self.assertEqual([v['id'] for v in picker['videos']], [self.vid2])

        # duplicates_trash rejects wrong stamp
        st, err = self.api('duplicates_trash', {'items': [{'id': self.vid1, 'stamp': [0, 0, 'bad']}]})
        self.assertEqual(st, 400)
        self.assertIn('error', err)

        # video_remove_archive removes DB record without deleting disk file
        st, res = self.api('video_remove_archive', {'ids': [self.vid2]})
        self.assertEqual(st, 200)
        self.assertEqual(res['removed'], 1)
        self.assertTrue(self.clip2.is_file())

        # video_trash reports partial errors cleanly when one item fails and one succeeds
        def selective_trash(path):
            p = Path(path)
            if p.name == 'intro.mp4':
                p.unlink()
        with patch('send2trash.win.modern.send2trash', side_effect=selective_trash):
            st, res = self.api('video_trash', {'ids': [self.vid1, 999999]})
        self.assertEqual(st, 200)
        self.assertEqual(res['removed'], 1)
        self.assertEqual(len(res['errors']), 1)
        self.assertFalse(self.clip1.exists())

    def test_desktop_bridge_relink_export_and_restore(self):
        from xueji.web_desktop import DesktopBridge
        import sys
        fake_webview = SimpleNamespace(FileDialog=SimpleNamespace(OPEN=1, SAVE=2, FOLDER=3))
        bridge = DesktopBridge(self.controller)
        moved = self.src / 'Unit1' / 'intro_renamed.mp4'
        moved.write_bytes(b'12345')
        outside = self.base / 'outside.mp4'
        outside.write_bytes(b'999')

        with patch.dict(sys.modules, {'webview': fake_webview}):
            # Outside source root rejected
            bridge.window = SimpleNamespace(create_file_dialog=lambda *a, **k: [str(outside)])
            res_bad = bridge.relink_video(self.vid1)
            self.assertIn('error', res_bad)

            # Valid relink succeeds
            bridge.window = SimpleNamespace(create_file_dialog=lambda *a, **k: [str(moved)])
            res_ok = bridge.relink_video(self.vid1)
            self.assertTrue(res_ok.get('ok'))
            self.assertEqual(res_ok['relative_path'], 'Unit1/intro_renamed.mp4')

            # Export and restore backup
            bk = self.base / 'bridge_export.xueji'
            bridge.window = SimpleNamespace(create_file_dialog=lambda *a, **k: str(bk))
            exp = bridge.export_backup()
            self.assertTrue(exp.get('ok'))
            self.assertTrue(bk.is_file())

            bridge.window = SimpleNamespace(create_file_dialog=lambda *a, **k: [str(bk)])
            with patch.object(self.controller, 'quiesce_workers', wraps=self.controller.quiesce_workers) as qmock:
                rst = bridge.restore_backup()
            self.assertTrue(rst.get('ok'))
            qmock.assert_called_once()

    def test_subtitle_api_endpoints_and_bridge_export(self):
        import subprocess
        import sys
        import time
        from xueji.subtitle_backends import MockAsrBackend, MockTranslator
        from xueji.thumbnails import find_ffmpeg
        from xueji.web_desktop import DesktopBridge

        # Replace clip1 with a real 3s MP4 with audio so FFmpeg PCM pipe succeeds
        subprocess.run(
            [
                str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error', '-y',
                '-f', 'lavfi', '-i', 'testsrc=size=160x90:rate=5',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000',
                '-t', '3', '-c:v', 'mpeg4', '-c:a', 'aac', '-shortest', str(self.clip1),
            ],
            check=True,
            capture_output=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        st1 = self.clip1.stat()
        store = Store(self.db_path)
        try:
            store.apply_scan(self.sid, [
                ScanEntry('Unit1/intro.mp4', st1.st_size, st1.st_mtime, 3.0, 160, 90),
                ScanEntry('Unit1/intro_hd.mp4', self.clip2.stat().st_size, self.clip2.stat().st_mtime, 180.0, 1920, 1080),
            ])
        finally:
            store.close()

        asr = MockAsrBackend(delay_sec=0.01)
        tr = MockTranslator(delay_sec=0.01)
        self.controller.subtitles._asr_factory = lambda _cfg: asr
        self.controller.subtitles._translator_factory = lambda _cfg: tr

        # Default disabled
        st, sub_st = self.api('subtitle_status')
        self.assertEqual(st, 200)
        self.assertFalse(sub_st['config']['enabled'])
        self.assertFalse(sub_st['config']['allow_mobile'])

        st, hw = self.api('subtitle_hardware')
        self.assertEqual(st, 200)
        self.assertIn(hw['recommended_device'], ('cuda', 'cpu'))

        # Save config & run pregen
        st, saved = self.api('subtitle_save_config', {'config': {'enabled': True, 'allow_mobile': True}})
        self.assertEqual(st, 200)
        self.assertTrue(saved['config']['enabled'])
        self.assertTrue(saved['config']['allow_mobile'])

        st, pg0 = self.api('subtitle_pregen_start', {'ids': [self.vid1]})
        self.assertEqual(st, 200)
        deadline = time.monotonic() + 10.0
        pg = pg0
        while time.monotonic() < deadline:
            st, pg = self.api('subtitle_pregen_status')
            self.assertEqual(st, 200)
            if not pg['running']:
                break
            time.sleep(0.05)
        self.assertFalse(pg['running'])
        self.assertEqual(pg['done'], 1)
        self.assertEqual(pg['errors'], [])

        # Detail drawer reports subtitle_cache
        st, detail = self.api('video_detail', {'id': self.vid1})
        self.assertEqual(st, 200)
        self.assertTrue(detail['subtitle_cache']['complete'])

        # Text export (SRT + VTT)
        st, exp_srt = self.api('subtitle_export_text', {'id': self.vid1, 'fmt': 'srt', 'mode': 'bilingual'})
        self.assertEqual(st, 200)
        self.assertIn('[译]', exp_srt['text'])
        st, exp_vtt = self.api('subtitle_export_text', {'id': self.vid1, 'fmt': 'vtt', 'mode': 'original'})
        self.assertEqual(st, 200)
        self.assertTrue(exp_vtt['text'].startswith('WEBVTT'))

        # DesktopBridge.export_subtitle blocks writing into source directory, succeeds outside
        fake_webview = SimpleNamespace(FileDialog=SimpleNamespace(OPEN=1, SAVE=2, FOLDER=3))
        bridge = DesktopBridge(self.controller)
        with patch.dict(sys.modules, {'webview': fake_webview}):
            inside_srt = self.src / 'Unit1' / 'intro.srt'
            bridge.window = SimpleNamespace(create_file_dialog=lambda *a, **k: str(inside_srt))
            bad_res = bridge.export_subtitle(self.vid1, 'srt', 'bilingual')
            self.assertIn('error', bad_res)
            self.assertFalse(inside_srt.exists())

            outside_srt = self.base / 'intro_export.srt'
            bridge.window = SimpleNamespace(create_file_dialog=lambda *a, **k: str(outside_srt))
            ok_res = bridge.export_subtitle(self.vid1, 'srt', 'bilingual')
            self.assertTrue(ok_res.get('ok'))
            self.assertTrue(outside_srt.is_file())
            self.assertIn('[译]', outside_srt.read_text(encoding='utf-8-sig'))

        # Unload & clear cache
        st, _ = self.api('subtitle_unload')
        self.assertEqual(st, 200)
        self.assertFalse(asr.is_loaded)
        st, cleared = self.api('subtitle_clear_cache', {'video_id': self.vid1})
        self.assertEqual(st, 200)
        self.assertEqual(cleared['deleted'], 1)


if __name__ == '__main__':
    unittest.main()
