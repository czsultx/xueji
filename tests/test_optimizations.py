"""Regression tests for P0/P1/P2 desktop core, storage, media, and UI optimizations."""
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zlib

import pywintypes

from tools.make_icon import png
from xueji.app import Application
from xueji.duplicates import candidates
from xueji.file_ops import _scoped_media_cache, copy_paths
from xueji.mpv_engine import MPV
from xueji.paths import normalize_relative, normalize_root
from xueji.scanner import ScanEntry, media_entry
from xueji.store import MAX_LIKE_COUNT, Store
from xueji.thumbnails import validate_png


def _png_with_chunk(extra_kind, extra_payload):
    base = png(256, 144, bytes([10, 20, 30, 255]) * (256 * 144))
    # Insert extra chunk right before IEND (last 12 bytes)
    chunk = (
        struct.pack('!I', len(extra_payload))
        + extra_kind
        + extra_payload
        + struct.pack('!I', zlib.crc32(extra_kind + extra_payload) & 0xffffffff)
    )
    return base[:-12] + chunk + base[-12:]


class OptimizationRegressionTests(unittest.TestCase):
    def test_paths_reject_control_chars_and_reserved_windows_names(self):
        for bad in ('CON.mp4', 'dir/nul.mkv', 'COM1', 'a\x01b.mp4', 'a\nb.mp4'):
            with self.assertRaises(ValueError, msg=bad):
                normalize_relative(bad)
        self.assertEqual(normalize_relative('dir/console.mp4'), 'dir/console.mp4')
        normalized = normalize_root(r'C:\foo\..\bar')
        self.assertEqual(normalized, os.path.abspath(r'C:\bar'))

    def test_scanner_catches_xml_parse_error_and_clamps_negative_values(self):
        with patch('xueji.scanner.MediaInfo.parse', side_effect=ET.ParseError('bad xml')):
            entry = media_entry('clip.mp4', 'clip.mp4', 100, 1.0)
            self.assertEqual((entry.duration, entry.width, entry.height), (0, 0, 0))

        class FakeTrack:
            duration = -5000
            width = -1920
            height = float('nan')

        class FakeInfo:
            video_tracks = [FakeTrack()]
            general_tracks = [FakeTrack()]

        with patch('xueji.scanner.MediaInfo.parse', return_value=FakeInfo()):
            entry = media_entry('clip.mp4', 'clip.mp4', 100, 1.0)
            self.assertEqual((entry.duration, entry.width, entry.height), (0.0, 0, 0))

    def test_thumbnails_validate_png_allows_hdr_color_chunks_and_rejects_unknown(self):
        hdr_png = _png_with_chunk(b'cICP', b'\x09\x10\x09\x00')
        validate_png(hdr_png)
        unknown_png = _png_with_chunk(b'zTXt', b'secret\x00\x00')
        with self.assertRaises(ValueError):
            validate_png(unknown_png)

    def test_mpv_screenshot_rejects_closed_handle(self):
        engine = object.__new__(MPV)
        engine.handle = None
        with self.assertRaises(RuntimeError):
            engine.screenshot(Path('frame.png'))

    def test_store_mark_folders_normalizes_and_clears_like_bonus(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'library.sqlite3')
            try:
                sid = store.add_source('Disk', str(Path(temp) / 'src'))
                store.apply_scan(sid, [ScanEntry('a/b/clip.mp4', 10, 1.0)])
                store.set_like_count(5, folder=(sid, 'a/b'))
                self.assertEqual(store.folder_metadata()[(sid, 'a/b')]['favorite'], 5)
                # Unliking with backslash path must also clear folder_like_bonus
                store.mark_folders([(sid, r'a\b')], 'favorite', False)
                self.assertEqual(store.folder_metadata()[(sid, 'a/b')]['favorite'], 0)
            finally:
                store.close()

    def test_store_add_like_prevents_int64_overflow(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'library.sqlite3')
            try:
                sid = store.add_source('Disk', str(Path(temp) / 'src'))
                store.apply_scan(sid, [ScanEntry('clip.mp4', 10, 1.0)])
                vid = store.videos()[0]['id']
                store.set_like_count(MAX_LIKE_COUNT, vid=vid)
                with self.assertRaises(ValueError):
                    store.add_like([vid])
            finally:
                store.close()

    def test_store_rejects_unrelated_third_party_sqlite_v0_database(self):
        with tempfile.TemporaryDirectory() as temp:
            foreign = Path(temp) / 'other.sqlite3'
            with sqlite3.connect(foreign) as db:
                db.execute('CREATE TABLE custom_app (id INTEGER PRIMARY KEY)')
            db.close()
            with self.assertRaises(ValueError):
                Store(foreign)

    def test_store_child_folders_unicode_casefold_length_safe(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'library.sqlite3')
            try:
                sid = store.add_source('Disk', str(Path(temp) / 'src'))
                store.apply_scan(sid, [ScanEntry('Straße/Sub/clip.mp4', 10, 1.0)])
                children = store.child_folders(sid, 'Straße')
                self.assertEqual(len(children), 1)
                self.assertEqual(children[0]['name'], 'Sub')
                self.assertEqual(children[0]['relative_path'], 'Straße/Sub')
                self.assertEqual(children[0]['video_count'], 1)
            finally:
                store.close()

    def test_video_config_skips_redundant_disk_write_when_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'library.sqlite3')
            try:
                sid = store.add_source('Disk', str(Path(temp) / 'src'))
                store.apply_scan(sid, [ScanEntry('a.mp4', 10, 1.0)])
                vid = store.videos()[0]['id']
                path = store.save_markers(vid, [{'time': 10.0, 'title': '重点'}])
                mtime_before = path.stat().st_mtime_ns
                with patch('xueji.video_config.os.replace', side_effect=AssertionError('Should not rewrite identical config')):
                    path2 = store.marker_config_path(vid)
                self.assertEqual(path2, path)
                self.assertEqual(path2.stat().st_mtime_ns, mtime_before)
            finally:
                store.close()

    def test_duplicates_rounds_seconds_boundary_and_validates_precision(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'library.sqlite3')
            try:
                sid = store.add_source('Disk', str(Path(temp) / 'src'))
                store.apply_scan(sid, [
                    ScanEntry('dir/a_1080p.mp4', 5000, 1.0, 9.9996, 1920, 1080),
                    ScanEntry('dir/b_720p.mp4', 3000, 1.0, 10.0004, 1280, 720),
                ])
                groups = candidates(store.db, 'seconds', sid, 'dir')
                self.assertEqual(len(groups), 1)
                self.assertEqual(groups[0][0][2], 10)
                with self.assertRaises(ValueError):
                    candidates(store.db, 'invalid')
            finally:
                store.close()

    def test_scoped_media_cache_and_clipboard_pywintypes_wrapping(self):
        full = {('dest/sub/a.mp4', 100, 1.0): (12.0, 1280, 720), ('other/b.mp4', 50, 1.0): (5.0, 640, 360)}
        scoped = _scoped_media_cache(full, 'Dest')
        self.assertEqual(scoped, {('sub/a.mp4', 100, 1.0): (12.0, 1280, 720)})

        with tempfile.TemporaryDirectory() as temp:
            clip = Path(temp) / 'a.mp4'
            clip.write_bytes(b'x')
            with patch('xueji.file_ops.cb.OpenClipboard', side_effect=pywintypes.error(5, 'OpenClipboard', 'Access is denied')):
                with self.assertRaises(OSError):
                    copy_paths([clip])

    def test_refresh_all_preserves_image_cache_by_default(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'library.sqlite3')
            sid = store.add_source('Disk', str(Path(temp) / 'src'))
            store.apply_scan(sid, [ScanEntry('a.mp4', 10, 1.0)])
            vid = store.videos()[0]['id']
            store.set_thumbnail(store.videos()[0], png(256, 144, bytes([1, 2, 3, 255]) * (256 * 144)))
            root = tk.Tk()
            root.withdraw()
            try:
                app = Application(root, store)
                first_img = app.cached_image(vid)
                self.assertIsNotNone(first_img)
                app.refresh_all()
                # Cache entry must still be present without re-decoding
                self.assertIn(vid, app.thumbnail_images)
                self.assertIs(app.thumbnail_images[vid], first_img)
                app.refresh_all(clear_images=True)
                self.assertNotIn(vid, app.thumbnail_images)
            finally:
                root.destroy()
                store.close()


if __name__ == '__main__':
    unittest.main()
