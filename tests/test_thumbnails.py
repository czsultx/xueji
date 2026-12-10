import hashlib
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
import sqlite3
import struct
import zlib
from unittest.mock import patch, Mock

from xueji.scanner import scan
from xueji.store import Store


class ThumbnailTests(unittest.TestCase):
    def test_cancel_running_decoder_reaps_owned_process(self):
        from xueji.thumbnails import extract_frame, ThumbnailCancelled
        process = Mock()
        process.poll.return_value = None
        with tempfile.TemporaryDirectory() as temp:
            clip = Path(temp) / 'video.mp4'
            clip.write_bytes(b'fixture')
            with patch('xueji.thumbnails.subprocess.Popen', return_value=process), \
                    patch('xueji.thumbnails.find_ffmpeg', return_value=Path('ffmpeg.exe')):
                with self.assertRaises(ThumbnailCancelled):
                    extract_frame(clip, cancelled=Mock(side_effect=[False, False, True]))
            process.kill.assert_called_once()
            process.communicate.assert_called_once()

    def test_v3_database_and_backup_upgrade(self):
        from xueji.scanner import ScanEntry
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            path = base / 'legacy.sqlite3'
            store = Store(path)
            sid = store.add_source('Old', str(base / 'source'))
            store.apply_scan(sid, [ScanEntry('course/lesson.mp4', 10, 1)])
            vid = store.videos()[0]['id']
            store.set_favorite([vid], True)
            store.close()
            with sqlite3.connect(path) as db:
                db.execute('DROP TABLE IF EXISTS milk_logs')
                db.execute('DROP TABLE IF EXISTS video_like_bonus')
                db.execute('DROP TABLE IF EXISTS folder_like_bonus')
                db.execute('DROP TABLE IF EXISTS media_info')
                db.execute('DROP TABLE IF EXISTS video_opens')
                db.execute('DROP TABLE IF EXISTS folder_opens')
                db.execute('DROP TABLE IF EXISTS folder_marks')
                db.execute('DROP TABLE IF EXISTS folder_tags')
                db.execute('DROP TABLE thumbnails')
                db.execute('DROP TABLE playback')
                db.execute('DROP TABLE video_configs')
                db.execute('PRAGMA user_version=3')
            db.close()
            backup = base / 'legacy.xueji'
            backup.write_bytes(path.read_bytes())
            store = Store(path)
            try:
                self.assertIsNone(store.thumbnail(vid))
                store.restore(backup)
                self.assertTrue(store.video(vid)['favorite'])
                self.assertEqual(store.folders(sid), ['course'])
                self.assertEqual(len(store.thumbnail_jobs(sid)), 1)
            finally:
                store.close()

    def test_thumbnail_module_exists(self):
        self.assertIsNotNone(importlib.util.find_spec('xueji.thumbnails'))

    def test_extract_real_frame_preserves_original_and_caches_offline(self):
        from xueji.thumbnails import (
            extract_frame, find_ffmpeg, is_png, is_webp,
            thumbnail_mime, to_tk_png, validate_png, validate_thumbnail,
            validate_webp, ThumbnailCancelled,
        )
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / 'videos'
            source.mkdir()
            video = source / 'short.mp4'
            subprocess.run([str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'testsrc=size=320x180:rate=10', '-t', '1', '-c:v', 'mpeg4', str(video)],
                           check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            original = (hashlib.sha256(video.read_bytes()).hexdigest(), video.stat().st_mtime_ns)
            webp = extract_frame(video)
            self.assertTrue(is_webp(webp))
            validate_webp(webp)
            validate_thumbnail(webp)
            self.assertEqual(thumbnail_mime(webp), 'image/webp')

            tk_png = to_tk_png(webp)
            self.assertTrue(is_png(tk_png))
            validate_png(tk_png)

            explicit_png = extract_frame(video, fmt='png')
            validate_png(explicit_png)
            validate_thumbnail(explicit_png)
            self.assertEqual(thumbnail_mime(explicit_png), 'image/png')

            self.assertEqual(original, (hashlib.sha256(video.read_bytes()).hexdigest(), video.stat().st_mtime_ns))
            with self.assertRaises(ThumbnailCancelled):
                extract_frame(video, cancelled=lambda: True)
            store = Store(base / 'library.sqlite3')
            try:
                sid = store.add_source('Video', str(source))
                store.apply_scan(sid, scan(source))
                job = store.thumbnail_jobs(sid)[0]
                saved_cnt = store.set_thumbnails_batch([(job, webp)])
                self.assertEqual(saved_cnt, 1)
                self.assertEqual(store.thumbnail_jobs(sid), [])
                archive = base / 'images.xueji'
                store.backup(archive)
                source.rename(base / 'offline')
                self.assertEqual(store.thumbnail(job['id']), webp)
                store.restore(archive)
                self.assertEqual(store.thumbnail(job['id']), webp)
                # Default relink clears cached thumbnail & playback path
                store.relink_video(job['id'], 'renamed.mp4')
                self.assertIsNone(store.thumbnail(job['id']))
                self.assertEqual(len(store.thumbnail_jobs(sid)), 1)
                # Preserving fingerprint keeps thumbnail and updates playback path
                job2 = store.thumbnail_jobs(sid)[0]
                store.set_thumbnail(job2, webp)
                store.save_playback(store.video(job2['id']), 0.5, 1.0)
                store.relink_video(job2['id'], 'renamed_again.mp4', preserve_fingerprint=True)
                self.assertEqual(store.thumbnail(job2['id']), webp)
                self.assertEqual(store.playback(job2['id'])['relative_path'], 'renamed_again.mp4')
            finally:
                store.close()

    def test_invalid_thumbnail_bytes_rejected(self):
        from xueji.thumbnails import validate_png, validate_thumbnail, validate_webp
        with self.assertRaises(ValueError):
            validate_png(b'invalid')
        with self.assertRaises(ValueError):
            validate_thumbnail(b'invalid')
        with self.assertRaises(ValueError):
            validate_webp(b'RIFF\x0c\x00\x00\x00WEBPVP8 ')
        # Reject oversized WebP keyframe dimensions (400x300 > 320x180)
        bad_vp8 = b'VP8 ' + struct.pack('<I', 10) + b'\x00\x00\x00\x9d\x01\x2a' + struct.pack('<HH', 400, 300)
        bad_riff = b'RIFF' + struct.pack('<I', 4 + len(bad_vp8)) + b'WEBP' + bad_vp8
        with self.assertRaises(ValueError):
            validate_webp(bad_riff)
        def chunk(kind, payload):
            return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload))
        header = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 256, 144, 8, 2, 0, 0, 0))
        with self.assertRaises(ValueError):
            validate_png(header + chunk(b'IEND', b''))
