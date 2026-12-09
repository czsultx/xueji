"""Tests for mobile/share.py and mobile/catalog.py (auth, HTTP streaming, RPC, safe mode)."""
import http.client
import io
import json
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'mobile') not in sys.path:
    sys.path.insert(0, str(ROOT / 'mobile'))

import share
from tools.make_icon import png
from xueji.scanner import ScanEntry
from xueji.store import Store


def _sample_thumb():
    return png(256, 144, bytes([40, 80, 120, 255]) * (256 * 144))


class _FakeSocket:
    """In-memory socket adapter so Handler can be tested over real HTTP/1.1 wire bytes without OS ports."""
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


class MobileServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.src = self.base / 'media'
        (self.src / 'Course').mkdir(parents=True)
        self.clip = self.src / 'Course' / 'lesson.mkv'
        self.clip.write_bytes(b'0123456789ABCDEF')
        self.empty_clip = self.src / 'Course' / 'empty.mp4'
        self.empty_clip.write_bytes(b'')
        self.db_path = self.base / 'library.sqlite3'
        store = Store(self.db_path)
        try:
            self.sid = store.add_source('DiskA', str(self.src))
            st1 = self.clip.stat()
            st2 = self.empty_clip.stat()
            store.apply_scan(self.sid, [
                ScanEntry('Course/lesson.mkv', st1.st_size, st1.st_mtime, 120.0, 1920, 1080),
                ScanEntry('Course/empty.mp4', st2.st_size, st2.st_mtime, 120.0, 1280, 720),
            ])
            vids = {v['name']: v for v in store.videos()}
            self.vid = vids['lesson.mkv']['id']
            self.empty_vid = vids['empty.mp4']['id']
            store.set_thumbnail(vids['lesson.mkv'], _sample_thumb())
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

    def request(self, method, path, body=None, headers=None, client_ip='192.168.1.50'):
        hdrs = {'Host': '192.168.1.10:8080', **(headers or {})}
        payload = body if isinstance(body, (bytes, bytearray)) else (body.encode('utf-8') if body else b'')
        if payload and 'Content-Length' not in hdrs:
            hdrs['Content-Length'] = str(len(payload))
        head = f'{method} {path} HTTP/1.1\r\n' + ''.join(f'{k}: {v}\r\n' for k, v in hdrs.items()) + '\r\n'
        sock = _FakeSocket(head.encode('utf-8') + payload)
        share.Handler(sock, (client_ip, 50000), self.server)
        resp = http.client.HTTPResponse(_FakeRespSocket(sock.response_bytes()), method=method)
        resp.begin()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data

    def api(self, payload, cookie=None):
        hdrs = {
            'Content-Type': 'application/json',
            'X-XueJi': 'catalog',
            'Cookie': cookie or f'other=1; session={self.server.token}',
        }
        status, _, data = self.request('POST', '/library', json.dumps(payload).encode('utf-8'), hdrs)
        return status, json.loads(data.decode('utf-8'))

    def test_auth_pairing_cookie_parsing_and_per_ip_rate_limit(self):
        status, hdrs, _ = self.request('GET', '/')
        self.assertEqual(status, 401)
        self.assertEqual(hdrs.get('X-Frame-Options'), 'DENY')
        self.assertIn("default-src 'self'", hdrs.get('Content-Security-Policy', ''))

        # Per-IP rate limit: 8 wrong PINs lock out attacker IP, while another LAN IP can still pair
        for _ in range(8):
            status, _, _ = self.request(
                'POST', '/pair', b'pin=00000000',
                {'Content-Type': 'application/x-www-form-urlencoded'},
                client_ip='192.168.1.99',
            )
            self.assertEqual(status, 403)
        status, _, _ = self.request(
            'POST', '/pair', f'pin={self.server.pin}'.encode(),
            {'Content-Type': 'application/x-www-form-urlencoded'},
            client_ip='192.168.1.99',
        )
        self.assertEqual(status, 429)

        # Legitimate phone IP succeeds -> 303 redirect to / with HttpOnly SameSite=Strict cookie
        status, hdrs, _ = self.request(
            'POST', '/pair', f'pin={self.server.pin}'.encode(),
            {'Content-Type': 'application/x-www-form-urlencoded'},
            client_ip='192.168.1.50',
        )
        self.assertEqual(status, 303)
        self.assertEqual(hdrs.get('Location'), '/')
        self.assertIn('HttpOnly', hdrs.get('Set-Cookie', ''))
        self.assertIn('SameSite=Strict', hdrs.get('Set-Cookie', ''))

        # Multiple cookies on same LAN IP must still authenticate cleanly
        status, _, body = self.request('GET', '/', headers={'Cookie': f'foo=bar; session={self.server.token}; baz=1'})
        self.assertEqual(status, 200)
        self.assertIn(b'parseHashView', body)

    def test_video_range_streaming_mime_zero_byte_and_cover_etag(self):
        cookie = {'Cookie': f'session={self.server.token}'}

        # Play page rendered from player.html with no unresolved placeholders
        status, _, body = self.request('GET', f'/play/{self.vid}', headers=cookie)
        self.assertEqual(status, 200)
        self.assertNotIn(b'{{TITLE}}', body)
        self.assertIn(b'lesson.mkv', body)

        # Cover returns PNG with ETag and supports 304 Not Modified
        status, hdrs, _ = self.request('GET', f'/cover/{self.vid}', headers=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get('Content-Type'), 'image/png')
        etag = hdrs.get('ETag')
        self.assertTrue(etag)
        status304, _, body304 = self.request('GET', f'/cover/{self.vid}', headers={**cookie, 'If-None-Match': etag})
        self.assertEqual(status304, 304)
        self.assertEqual(body304, b'')

        # Video Range streaming + explicit MKV MIME
        status, hdrs, chunk = self.request('GET', f'/video/{self.vid}', headers={**cookie, 'Range': 'bytes=4-9'})
        self.assertEqual(status, 206)
        self.assertEqual(chunk, b'456789')
        self.assertEqual(hdrs.get('Content-Range'), 'bytes 4-9/16')
        self.assertEqual(hdrs.get('Content-Type'), 'video/x-matroska')
        self.assertEqual(hdrs.get('X-Content-Type-Options'), 'nosniff')

        # Suffix range
        status, _, suffix = self.request('GET', f'/video/{self.vid}', headers={**cookie, 'Range': 'bytes=-4'})
        self.assertEqual(status, 206)
        self.assertEqual(suffix, b'CDEF')

        # Zero-byte file: 200 without Range, 416 with Range
        status, _, empty_body = self.request('GET', f'/video/{self.empty_vid}', headers=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(empty_body, b'')
        status, hdrs, _ = self.request('GET', f'/video/{self.empty_vid}', headers={**cookie, 'Range': 'bytes=0-'})
        self.assertEqual(status, 416)
        self.assertEqual(hdrs.get('Content-Range'), 'bytes */0')

    def test_library_rpc_blank_marker_list_privacy_and_safe_mode_gate(self):
        # Single-RPC list + include_home strips root and exposes has_thumb
        status, data = self.api({'op': 'list', 'source': self.sid, 'folder': 'Course', 'include_home': True})
        self.assertEqual(status, 200)
        self.assertIn('home', data)
        self.assertFalse(data['home']['allow_file_ops'])
        by_name = {v['name']: v for v in data['videos']}
        self.assertNotIn('root', by_name['lesson.mkv'])
        self.assertTrue(by_name['lesson.mkv']['has_thumb'])
        self.assertFalse(by_name['empty.mp4']['has_thumb'])

        # Blank marker title succeeds with default timestamp label, and unmark removes single match
        status, detail = self.api({'op': 'marker', 'id': self.vid, 'position': 65.0, 'title': ''})
        self.assertEqual(status, 200)
        self.assertEqual(len(detail['markers']), 1)
        self.assertEqual(detail['markers'][0]['title'], '标记 00:01:05')
        status, detail = self.api({'op': 'unmark', 'id': self.vid, 'marker': detail['markers'][0]})
        self.assertEqual(status, 200)
        self.assertEqual(detail['markers'], [])

        # Tags rejects bare string instead of splitting characters
        status, err = self.api({'op': 'tags', 'id': self.vid, 'tags': 'Python'})
        self.assertEqual(status, 400)
        self.assertIn('error', err)

        # Case-insensitive folder operations work
        status, _ = self.api({'op': 'folder_like', 'source': self.sid, 'folder': 'course'})
        self.assertEqual(status, 200)

        # Safe mode blocks destructive/arbitrary host ops
        for blocked in (
            {'op': 'source_add', 'name': 'X', 'root': str(self.base)},
            {'op': 'trash_folder', 'source': self.sid, 'relative': 'Course'},
            {'op': 'backup', 'path': str(self.base / 'custom.xueji')},
        ):
            status, err = self.api(blocked)
            self.assertEqual(status, 400, blocked)
            self.assertIn('安全共享模式', err['error'])

    def test_trash_folder_normalizes_path_and_verifies_recycle_success(self):
        self.server.allow_file_ops = True
        # If send2trash does not actually remove the folder, DB records must remain intact
        with patch('send2trash.win.modern.send2trash', side_effect=lambda p: None):
            status, _ = self.api({'op': 'trash_folder', 'source': self.sid, 'relative': r'Course'})
            self.assertNotEqual(status, 200)
        status, data = self.api({'op': 'list', 'source': self.sid, 'recursive': True})
        self.assertEqual(len(data['videos']), 2)

        # When send2trash removes the folder, backslash-formatted relative path still clears DB cleanly
        nested = self.src / 'Course' / 'Sub'
        nested.mkdir()
        with patch('send2trash.win.modern.send2trash', side_effect=lambda p: shutil.rmtree(p)):
            status, _ = self.api({'op': 'trash_folder', 'source': self.sid, 'relative': r'Course\Sub'})
            self.assertEqual(status, 200)
            status, _ = self.api({'op': 'trash_folder', 'source': self.sid, 'relative': 'Course'})
            self.assertEqual(status, 200)
        status, data = self.api({'op': 'list', 'source': self.sid, 'recursive': True})
        self.assertEqual(data['videos'], [])

    def test_mobile_continue_watching_sorting_and_milk_backfill(self):
        store = Store(self.db_path)
        try:
            v = store.video(self.vid)
            store.save_playback(v, 30.0, 120.0)
        finally:
            store.close()

        status, home = self.api({'op': 'home'})
        self.assertEqual(status, 200)
        self.assertEqual(home['counts']['continue_watching'], 1)
        self.assertEqual(len(home['continue_videos']), 1)
        self.assertAlmostEqual(home['continue_videos'][0]['play_position'], 30.0)

        status, cw = self.api({'op': 'list', 'continue_watching': True})
        self.assertEqual(status, 200)
        self.assertEqual([x['id'] for x in cw['videos']], [self.vid])

        status, by_size = self.api({'op': 'list', 'source': self.sid, 'recursive': True, 'sort': 'size'})
        self.assertEqual(status, 200)
        self.assertEqual(by_size['videos'][0]['name'], 'lesson.mkv')

        status, mk = self.api({
            'op': 'milk', 'id': self.vid, 'position': 15.0, 'note': '手机补记',
            'recorded_at': '2025-10-01T21:00',
        })
        self.assertEqual(status, 200)
        self.assertEqual(mk['milk_entry']['recorded_at'], '2025-10-01T21:00:00')

        # milk_update edits note & recorded_at
        log_id = mk['milk_entry']['id']
        status, upd = self.api({
            'op': 'milk_update', 'log_id': log_id, 'note': '修改后备注', 'recorded_at': '2025-10-02T22:30',
        })
        self.assertEqual(status, 200)
        self.assertTrue(upd['ok'])
        status, mstats = self.api({'op': 'milk_stats', 'year': 2025})
        self.assertEqual(mstats['timeline'][0]['note'], '修改后备注')
        self.assertEqual(mstats['timeline'][0]['recorded_at'], '2025-10-02T22:30:00')

        # queue respects sort parameter
        status, q_size = self.api({'op': 'queue', 'source': self.sid, 'recursive': True, 'sort': 'size'})
        self.assertEqual(status, 200)
        self.assertEqual(q_size[0]['id'], self.vid)

    def test_head_gzip_multichunk_download_if_range_malformed_range_and_host_guard(self):
        import gzip
        # Add a >512 KB clip to verify multi-chunk streaming and /download Content-Disposition
        big = self.src / 'Course' / '大视频 test.mp4'
        big_data = (b'ABCDEFGH' * (70 * 1024))  # 560 KiB
        big.write_bytes(big_data)
        store = Store(self.db_path)
        try:
            st_big = big.stat()
            store.apply_scan(self.sid, [
                ScanEntry('Course/lesson.mkv', self.clip.stat().st_size, self.clip.stat().st_mtime, 120.0, 1920, 1080),
                ScanEntry('Course/empty.mp4', 0, self.empty_clip.stat().st_mtime, 120.0, 1280, 720),
                ScanEntry('Course/大视频 test.mp4', st_big.st_size, st_big.st_mtime, 300.0, 1920, 1080),
            ])
            big_vid = {v['name']: v['id'] for v in store.videos()}['大视频 test.mp4']
        finally:
            store.close()

        cookie = {'Cookie': f'session={self.server.token}'}

        # Host check rejects mismatched host when server_address is bound
        self.server.server_address = ('192.168.1.10', 8080)
        st, _, _ = self.request('GET', '/', headers={**cookie, 'Host': 'evil.com:8080'})
        self.assertEqual(st, 403)

        # HEAD on /video/<id> returns headers without body
        st, hdrs, body = self.request('HEAD', f'/video/{big_vid}', headers=cookie)
        self.assertEqual(st, 200)
        self.assertEqual(int(hdrs.get('Content-Length', 0)), len(big_data))
        self.assertEqual(body, b'')
        etag = hdrs.get('ETag')
        self.assertTrue(etag)

        # If-Range matching ETag -> 206; mismatched ETag -> full 200
        st, _, chunk = self.request('GET', f'/video/{big_vid}', headers={**cookie, 'Range': 'bytes=0-15', 'If-Range': etag})
        self.assertEqual(st, 206)
        self.assertEqual(chunk, big_data[:16])
        st, _, full_body = self.request('GET', f'/video/{big_vid}', headers={**cookie, 'Range': 'bytes=0-15', 'If-Range': '"stale"'})
        self.assertEqual(st, 200)
        self.assertEqual(len(full_body), len(big_data))

        # Multi-chunk /download/<id> streams full bytes with ASCII fallback + filename*
        st, hdrs, dl = self.request('GET', f'/download/{big_vid}', headers=cookie)
        self.assertEqual(st, 200)
        self.assertEqual(dl, big_data)
        cd = hdrs.get('Content-Disposition', '')
        self.assertIn('attachment; filename="', cd)
        self.assertIn("filename*=UTF-8''", cd)

        # Malformed Range -> 416 with Content-Length: 0
        for bad_range in ('bytes=999-100', 'bytes=abc-def', 'bytes=99999999-'):
            st, hdrs, body = self.request('GET', f'/video/{self.vid}', headers={**cookie, 'Range': bad_range})
            self.assertEqual(st, 416, bad_range)
            self.assertEqual(hdrs.get('Content-Length'), '0')
            self.assertEqual(body, b'')

        # Gzip compression on / and /library
        st, hdrs, gz_html = self.request('GET', '/', headers={**cookie, 'Accept-Encoding': 'gzip, deflate'})
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get('Content-Encoding'), 'gzip')
        self.assertIn(b'parseHashView', gzip.decompress(gz_html))

        # source_add rejects directory containing the SQLite database
        self.server.allow_file_ops = True
        st, err = self.api({'op': 'source_add', 'name': 'DBParent', 'root': str(self.base)})
        self.assertEqual(st, 400)
        self.assertIn('数据库', err['error'])

    def test_beacon_proto_version_and_concurrent_rpc_and_streaming(self):
        from concurrent.futures import ThreadPoolExecutor
        from xueji.catalog_service import StorePool

        beacon = share.LanDiscoveryBeacon('192.168.1.10', 8080, name='LabPC')
        payload = json.loads(beacon.payload_bytes().decode('utf-8'))
        self.assertEqual(payload['proto'], 1)
        self.assertNotIn('pin', payload)

        # Wire StorePool + heavy_lock onto self.server and stress concurrent RPC + Range streaming
        pool = StorePool(self.db_path)
        self.server.pool = pool
        self.server.heavy_lock = threading.Lock()
        cookie = {'Cookie': f'session={self.server.token}'}
        try:
            def worker(idx):
                if idx % 2 == 0:
                    st, data = self.api({'op': 'list', 'source': self.sid, 'recursive': True})
                    return st == 200 and len(data['videos']) == 2
                st, _, chunk = self.request('GET', f'/video/{self.vid}', headers={**cookie, 'Range': 'bytes=2-7'})
                return st == 206 and chunk == b'234567'

            with ThreadPoolExecutor(max_workers=8) as ex:
                results = list(ex.map(worker, range(24)))
            self.assertTrue(all(results), results)
        finally:
            pool.close_all()

    def test_mobile_subtitle_rpc_permission_gate_polling_and_export(self):
        import subprocess
        import time
        from xueji.subtitle_backends import MockAsrBackend, MockTranslator
        from xueji.subtitles import SubtitleService
        from xueji.thumbnails import find_ffmpeg

        talk = self.src / 'Course' / 'talk.mp4'
        subprocess.run(
            [
                str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error',
                '-f', 'lavfi', '-i', 'testsrc=size=160x90:rate=5',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000',
                '-t', '3', '-c:v', 'mpeg4', '-c:a', 'aac', '-shortest', str(talk),
            ],
            check=True,
            capture_output=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        st_t = talk.stat()
        store = Store(self.db_path)
        try:
            store.apply_scan(self.sid, [
                ScanEntry('Course/lesson.mkv', self.clip.stat().st_size, self.clip.stat().st_mtime, 120.0, 1920, 1080),
                ScanEntry('Course/empty.mp4', 0, self.empty_clip.stat().st_mtime, 120.0, 1280, 720),
                ScanEntry('Course/talk.mp4', st_t.st_size, st_t.st_mtime, 3.0, 160, 90),
            ])
            talk_vid = {v['name']: v['id'] for v in store.videos()}['talk.mp4']
        finally:
            store.close()

        svc = SubtitleService(
            self.db_path,
            asr_factory=lambda _cfg: MockAsrBackend(delay_sec=0.01),
            translator_factory=lambda _cfg: MockTranslator(delay_sec=0.01),
        )
        self.server.subtitle_service = svc
        cookie = {'Cookie': f'session={self.server.token}'}
        try:
            # Player page exposes AI subtitle UI hooks
            st, _, play_html = self.request('GET', f'/play/{talk_vid}', headers=cookie)
            self.assertEqual(st, 200)
            self.assertIn(b'id="aiSubBox"', play_html)
            self.assertIn(b'id="subBarBtn"', play_html)

            # Default disabled -> sub_status reflects off, sub_start blocked
            st, sst = self.api({'op': 'sub_status', 'id': talk_vid})
            self.assertEqual(st, 200)
            self.assertFalse(sst['enabled'])
            self.assertFalse(sst['allow_mobile'])

            st, err1 = self.api({'op': 'sub_start', 'id': talk_vid, 'position': 0.0, 'mode': 'bilingual'})
            self.assertEqual(st, 400)
            self.assertIn('未开启', err1['error'])

            # Global enabled without mobile permission -> still blocked
            svc.save_config({'enabled': True, 'allow_mobile': False})
            st, err2 = self.api({'op': 'sub_start', 'id': talk_vid, 'position': 0.0, 'mode': 'bilingual'})
            self.assertEqual(st, 400)
            self.assertIn('手机', err2['error'])

            # Enable mobile permission -> sub_start + GET /subtitles/<id> polling completes
            svc.save_config({'enabled': True, 'allow_mobile': True})
            st, started = self.api({'op': 'sub_start', 'id': talk_vid, 'position': 0.0, 'mode': 'bilingual'})
            self.assertEqual(st, 200)
            self.assertEqual(started['video_id'], talk_vid)

            st, seek_res = self.api({'op': 'sub_seek', 'id': talk_vid, 'position': 0.5})
            self.assertEqual(st, 200)
            self.assertTrue(seek_res['ok'])

            deadline = time.monotonic() + 8.0
            snap = None
            while time.monotonic() < deadline:
                st, _, raw = self.request('GET', f'/subtitles/{talk_vid}?since=0&pos=0.5', headers=cookie)
                self.assertEqual(st, 200)
                snap = json.loads(raw.decode('utf-8'))
                if snap.get('complete'):
                    break
                time.sleep(0.05)
            self.assertTrue(snap and snap['complete'], snap)
            self.assertGreater(len(snap['cues']), 0)

            # Export SRT & VTT + HEAD
            st, hdrs, srt_raw = self.request('GET', f'/subtitles/{talk_vid}.srt?mode=bilingual', headers=cookie)
            self.assertEqual(st, 200)
            self.assertTrue(srt_raw.startswith(b'\xef\xbb\xbf'))
            self.assertIn('[译]', srt_raw.decode('utf-8-sig'))
            self.assertIn('attachment;', hdrs.get('Content-Disposition', ''))

            st, hdrs_h, head_body = self.request('HEAD', f'/subtitles/{talk_vid}.srt', headers=cookie)
            self.assertEqual(st, 200)
            self.assertEqual(head_body, b'')
            self.assertGreater(int(hdrs_h.get('Content-Length', 0)), 0)

            st, _, vtt_raw = self.request('GET', f'/subtitles/{talk_vid}.vtt?mode=original', headers=cookie)
            self.assertEqual(st, 200)
            self.assertTrue(vtt_raw.decode('utf-8').startswith('WEBVTT'))

            # Stop live session
            st, stopped = self.api({'op': 'sub_stop', 'id': talk_vid})
            self.assertEqual(st, 200)
            self.assertTrue(stopped['ok'])
        finally:
            self.server.subtitle_service = None
            svc.shutdown()


if __name__ == '__main__':
    unittest.main()
