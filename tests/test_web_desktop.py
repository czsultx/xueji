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

from tools.make_icon import png
from xueji.player import CinemaSlider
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
        self.assertIsNone(re.search(r'\b(prompt|confirm|alert)\s*\(', html))

    def test_cinema_slider_widget_updates_and_markers(self):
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


if __name__ == '__main__':
    unittest.main()
