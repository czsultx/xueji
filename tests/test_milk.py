"""Tests for milk logging across SQLite store, backup/restore, PC UI, and mobile LAN API."""
from datetime import datetime
import http.client
import io
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile
import threading
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'mobile') not in sys.path:
    sys.path.insert(0, str(ROOT / 'mobile'))

import share
from xueji.app import Application
from xueji.dialogs import MilkDialog
from xueji.scanner import ScanEntry
from xueji.store import Store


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


class MilkStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.src = self.base / 'media'
        self.src.mkdir()
        self.store = Store(self.base / 'library.sqlite3')
        self.sid = self.store.add_source('资料盘', str(self.src))
        self.store.apply_scan(self.sid, [
            ScanEntry('A/alpha.mp4', 100, 1.0, 600.0, 1920, 1080),
            ScanEntry('B/beta.mp4', 200, 2.0, 900.0, 1920, 1080),
        ])
        vids = {v['name']: v['id'] for v in self.store.videos()}
        self.vid_a = vids['alpha.mp4']
        self.vid_b = vids['beta.mp4']

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_add_update_delete_timeline_and_annual_stats(self):
        cur_year = datetime.now().year
        prev_year = cur_year - 1
        e1 = self.store.add_milk_log(
            self.vid_a, position=125.5, note='经典段落', recorded_at=f'{cur_year}-03-10T21:15:00'
        )
        e2 = self.store.add_milk_log(
            self.vid_a, position=310.0, note='', recorded_at=f'{cur_year}-03-10T23:40:00'
        )
        e3 = self.store.add_milk_log(
            self.vid_b, position=45.0, note='不错', recorded_at=f'{cur_year}-05-02T19:00:00'
        )
        e4 = self.store.add_milk_log(
            self.vid_a, position=80.0, note='去年', recorded_at=f'{prev_year}-11-20T22:00:00'
        )

        self.assertEqual(self.store.milk_years(), [cur_year, prev_year])
        counts = self.store.counts()
        self.assertEqual(counts['milk_total'], 4)
        self.assertEqual(counts['milk_year'], 3)

        summary = self.store.milk_summary(year=cur_year)
        self.assertEqual(summary['total'], 3)
        self.assertEqual(summary['days'], 2)
        self.assertEqual(summary['videos'], 2)
        self.assertEqual(summary['monthly'][2], 2)  # March
        self.assertEqual(summary['monthly'][4], 1)  # May
        self.assertEqual(summary['top_video']['video_id'], self.vid_a)
        self.assertEqual(summary['top_video']['year_count'], 2)
        self.assertEqual(summary['top_video']['total_count'], 3)

        stats = self.store.milk_video_stats(year=cur_year)
        self.assertEqual([r['video_id'] for r in stats], [self.vid_a, self.vid_b])
        self.assertEqual(stats[0]['year_count'], 2)
        self.assertEqual(stats[0]['total_count'], 3)
        self.assertEqual(stats[0]['days_count'], 1)

        tl = self.store.milk_timeline(year=cur_year)
        self.assertEqual([r['id'] for r in tl], [e3['id'], e2['id'], e1['id']])
        self.assertEqual(len(self.store.milk_timeline(year=cur_year, month=3)), 2)
        self.assertEqual(len(self.store.milk_timeline(year=cur_year, query='经典')), 1)
        self.assertEqual(len(self.store.milk_timeline(video_id=self.vid_a)), 3)

        # Update note and delete one log
        self.store.update_milk_log(e2['id'], note='补充备注')
        updated = [r for r in self.store.milk_timeline(year=cur_year) if r['id'] == e2['id']][0]
        self.assertEqual(updated['note'], '补充备注')
        self.assertTrue(self.store.delete_milk_log(e4['id']))
        self.assertEqual(self.store.milk_years(), [cur_year])

    def test_deleted_video_preserves_snapshot_and_survives_backup_restore(self):
        cur_year = datetime.now().year
        self.store.add_milk_log(self.vid_a, position=66.0, note='删除前', recorded_at=f'{cur_year}-06-01T20:00:00')
        self.store.add_milk_log(self.vid_b, position=12.0, note='保留', recorded_at=f'{cur_year}-06-02T20:00:00')
        self.store.delete_videos([self.vid_a])

        tl = self.store.milk_timeline(year=cur_year)
        self.assertEqual(len(tl), 2)
        removed = [r for r in tl if not r['video_exists']][0]
        self.assertIsNone(removed['video_id'])
        self.assertEqual(removed['video_name'], 'alpha.mp4')
        self.assertEqual(removed['source_name'], '资料盘')

        backup = self.base / 'with-milk.xueji'
        self.store.backup(backup)
        self.store.delete_milk_log(removed['id'])
        self.assertEqual(len(self.store.milk_timeline(year=cur_year)), 1)
        self.store.restore(backup)
        self.assertEqual(len(self.store.milk_timeline(year=cur_year)), 2)

        # Corrupt milk_logs row must be rejected before mutating live DB
        bad = self.base / 'bad-milk.xueji'
        self.store.backup(bad)
        with sqlite3.connect(bad) as conn:
            conn.execute("UPDATE milk_logs SET recorded_at='not-a-date'")
        conn.close()
        with self.assertRaises(ValueError):
            self.store.restore(bad)
        self.assertEqual(len(self.store.milk_timeline(year=cur_year)), 2)

    def test_v10_backup_restores_into_v11(self):
        self.store.add_milk_log(self.vid_a, position=10.0, note='将清空')
        v10_path = self.base / 'v10.xueji'
        self.store.backup(v10_path)
        with sqlite3.connect(v10_path) as conn:
            conn.execute('DROP TABLE IF EXISTS subtitles')
            conn.execute('DROP TABLE milk_logs')
            conn.execute('PRAGMA user_version=10')
        conn.close()
        self.store.restore(v10_path)
        self.assertEqual(self.store.milk_timeline(), [])
        self.assertEqual(len(self.store.videos()), 2)

    def test_validation_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            self.store.add_milk_log(self.vid_a, position=-1)
        with self.assertRaises(ValueError):
            self.store.add_milk_log(self.vid_a, position=float('nan'))
        with self.assertRaises(ValueError):
            self.store.add_milk_log(self.vid_a, note='x' * 501)
        with self.assertRaises(ValueError):
            self.store.add_milk_log(self.vid_a, recorded_at='2026/12/08 10:00')


class MilkDesktopUITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.store = Store(self.base / 'library.sqlite3')
        self.sid = self.store.add_source('测试盘', str(self.base / 'absent'))
        self.store.apply_scan(self.sid, [
            ScanEntry('课程/第一集.mp4', 100, 1.0, 300.0, 1920, 1080),
            ScanEntry('课程/第二集.mp4', 200, 2.0, 400.0, 1920, 1080),
        ])
        vids = {v['name']: v['id'] for v in self.store.videos()}
        self.vid1 = vids['第一集.mp4']
        self.vid2 = vids['第二集.mp4']

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_embedded_milk_nav_and_dialog(self):
        cur_year = datetime.now().year
        self.store.add_milk_log(self.vid1, position=90.0, note='第一杯', recorded_at=f'{cur_year}-08-15T22:00:00')
        self.store.add_milk_log(self.vid1, position=180.0, note='第二杯', recorded_at=f'{cur_year}-08-16T23:00:00')
        self.store.add_milk_log(self.vid2, position=30.0, note='', recorded_at=f'{cur_year}-08-16T23:30:00')

        root = tk.Tk()
        root.withdraw()
        try:
            # Verify MilkDialog submit (empty & non-empty) and cancel
            with patch('xueji.dialogs.Form.finish'):
                dlg = MilkDialog(root, '第一集.mp4', position=90.0, counts={'year': 2, 'total': 2})
            dlg.note_var.set('  好喝  ')
            dlg.submit()
            self.assertEqual(dlg.result, '好喝')

            with patch('xueji.dialogs.Form.finish'):
                dlg_empty = MilkDialog(root, '第一集.mp4', position=0.0)
            dlg_empty.submit()
            self.assertEqual(dlg_empty.result, '')

            app = Application(root, self.store)
            self.assertTrue(app.nav.exists('milk'))
            self.assertIn('3', app.nav.item('milk', 'text'))

            # Switch to embedded milk page
            app.navigate('milk')
            self.assertEqual(app.current_nav, 'milk')
            self.assertTrue(app.milk_view.winfo_manager())
            self.assertFalse(app.catalog_view.winfo_manager())

            # Check timeline date groups & ranking rows
            date_groups = app.milk_view.timeline_tree.get_children()
            self.assertEqual(len(date_groups), 2)
            self.assertEqual(len(app.milk_view.timeline_rows), 3)
            stat_items = app.milk_view.stats_tree.get_children()
            self.assertEqual(len(stat_items), 2)
            self.assertEqual(app.milk_view.video_rows[stat_items[0]]['video_id'], self.vid1)
            self.assertEqual(app.milk_view.video_rows[stat_items[0]]['year_count'], 2)

            # Filter timeline to vid2 from stats
            app.milk_view._filter_to_video_entry(app.milk_view.video_rows[stat_items[1]])
            self.assertEqual(len(app.milk_view.timeline_rows), 1)
            app.milk_view.clear_filters()
            self.assertEqual(len(app.milk_view.timeline_rows), 3)

            # Switch back to catalog view
            app.navigate('all')
            self.assertEqual(app.current_nav, 'all')
            self.assertTrue(app.catalog_view.winfo_manager())
            self.assertFalse(app.milk_view.winfo_manager())
            app.milk_view.stop_polling()
        finally:
            root.destroy()


class MilkMobileApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.src = self.base / 'media'
        self.src.mkdir()
        self.clip = self.src / 'clip.mp4'
        self.clip.write_bytes(b'0123456789')
        self.db_path = self.base / 'library.sqlite3'
        store = Store(self.db_path)
        try:
            sid = store.add_source('Disk', str(self.src))
            st = self.clip.stat()
            store.apply_scan(sid, [ScanEntry('clip.mp4', st.st_size, st.st_mtime, 120.0, 1280, 720)])
            self.vid = store.videos()[0]['id']
        finally:
            store.close()
        self.server = SimpleNamespace(
            db=self.db_path,
            pin='12345678',
            token=secrets.token_hex(32),
            lock=threading.Lock(),
            auth_lock=threading.Lock(),
            attempts={},
            allow_file_ops=False,
        )

    def tearDown(self):
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        hdrs = {'Host': '192.168.1.10:8080', **(headers or {})}
        payload = body if isinstance(body, (bytes, bytearray)) else (body.encode('utf-8') if body else b'')
        if payload and 'Content-Length' not in hdrs:
            hdrs['Content-Length'] = str(len(payload))
        head = f'{method} {path} HTTP/1.1\r\n' + ''.join(f'{k}: {v}\r\n' for k, v in hdrs.items()) + '\r\n'
        sock = _FakeSocket(head.encode('utf-8') + payload)
        share.Handler(sock, ('192.168.1.50', 50000), self.server)
        resp = http.client.HTTPResponse(_FakeRespSocket(sock.response_bytes()), method=method)
        resp.begin()
        return resp.status, dict(resp.getheaders()), resp.read()

    def api(self, payload):
        hdrs = {
            'Content-Type': 'application/json',
            'X-XueJi': 'catalog',
            'Cookie': f'session={self.server.token}',
        }
        status, _, data = self.request('POST', '/library', json.dumps(payload).encode('utf-8'), hdrs)
        return status, json.loads(data.decode('utf-8'))

    def test_mobile_milk_rpc_and_web_player_html(self):
        # Play page exposes milk button & confirmation modal
        status, _, html = self.request('GET', f'/play/{self.vid}', headers={'Cookie': f'session={self.server.token}'})
        self.assertEqual(status, 200)
        text = html.decode('utf-8')
        self.assertIn('id="milkBtn"', text)
        self.assertIn('id="milkModal"', text)

        # Opening video returns initial milk counts = 0
        status, data = self.api({'op': 'open', 'id': self.vid})
        self.assertEqual(status, 200)
        self.assertEqual(data['milk']['year'], 0)
        self.assertEqual(data['milk']['total'], 0)

        # Logging milk works in default safe mode (allow_file_ops=False)
        status, data = self.api({'op': 'milk', 'id': self.vid, 'position': 42.5, 'note': '手机打卡'})
        self.assertEqual(status, 200)
        self.assertEqual(data['milk']['year'], 1)
        self.assertEqual(data['milk']['total'], 1)
        self.assertEqual(data['milk_entry']['note'], '手机打卡')
        self.assertAlmostEqual(data['milk_entry']['position'], 42.5)
        log_id = data['milk_entry']['id']

        # Shared PC Store immediately sees the mobile record
        store = Store(self.db_path)
        try:
            tl = store.milk_timeline()
            self.assertEqual(len(tl), 1)
            self.assertEqual(tl[0]['note'], '手机打卡')
            self.assertAlmostEqual(tl[0]['position'], 42.5)
        finally:
            store.close()

        # milk_stats & milk_delete RPCs
        status, stats = self.api({'op': 'milk_stats', 'year': datetime.now().year})
        self.assertEqual(status, 200)
        self.assertEqual(stats['summary']['total'], 1)
        self.assertEqual(len(stats['videos']), 1)

        status, res = self.api({'op': 'milk_delete', 'log_id': log_id})
        self.assertEqual(status, 200)
        self.assertTrue(res['ok'])


if __name__ == '__main__':
    unittest.main()
