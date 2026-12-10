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

    def test_store_pool_bounded_and_cover_epoch_isolation(self):
        from concurrent.futures import ThreadPoolExecutor
        from xueji.catalog_service import StorePool
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / 'library.sqlite3'
            store = Store(db_path)
            try:
                sid = store.add_source('Disk', str(Path(temp) / 'src'))
                store.apply_scan(sid, [ScanEntry('a.mp4', 10, 1.0), ScanEntry('b.mp4', 20, 2.0)])
                rows = store.videos()
                v1, v2 = rows[0], rows[1]
                thumb = png(256, 144, bytes([1, 2, 3, 255]) * (256 * 144))
                store.set_thumbnail(v1, thumb)
                store.set_thumbnail(v2, thumb)
            finally:
                store.close()

            pool = StorePool(db_path, max_conns=2)
            try:
                def _touch(_i):
                    with pool.borrow_store() as s:
                        return s.counts()['total']

                with ThreadPoolExecutor(max_workers=6) as ex:
                    self.assertEqual(list(ex.map(_touch, range(12))), [2] * 12)
                self.assertLessEqual(len(pool._live_stores), 2)

                first_c1 = pool.get_cover(v1['id'])
                first_c2 = pool.get_cover(v2['id'])
                self.assertIsNotNone(first_c1)
                self.assertIsNotNone(first_c2)
                # Unrelated DB write must NOT invalidate cover cache
                with pool.borrow_store() as s:
                    s.record_video_open(v1['id'])
                self.assertIs(pool.get_cover(v1['id']), first_c1)
                # Surgical single-video invalidation keeps v2 cached
                pool.invalidate_covers(v1['id'])
                self.assertIsNot(pool.get_cover(v1['id']), first_c1)
                self.assertIs(pool.get_cover(v2['id']), first_c2)
                # Global epoch invalidation clears everything
                pool.invalidate_covers()
                self.assertIsNot(pool.get_cover(v2['id']), first_c2)
            finally:
                pool.close_all()

    def test_win32_ui_64bit_signatures_dpi_and_activator(self):
        import ctypes
        import threading
        from xueji.win32_ui import (
            InstanceActivator, dwmapi_dll, enable_dpi_awareness,
            kernel32_dll, signal_existing_instance, user32_dll,
        )
        if os.name != 'nt':
            return
        k = kernel32_dll()
        u = user32_dll()
        d = dwmapi_dll()
        self.assertIs(k.CreateJobObjectW.restype, ctypes.c_void_p)
        self.assertIs(k.CreateEventW.restype, ctypes.c_void_p)
        self.assertIs(u.GetParent.restype, ctypes.c_void_p)
        self.assertIs(u.FindWindowW.restype, ctypes.c_void_p)
        self.assertIs(d.DwmSetWindowAttribute.argtypes[0], ctypes.c_void_p)
        self.assertIsInstance(enable_dpi_awareness(), bool)

        woke = threading.Event()
        ident = f'test-{os.getpid()}-wake'
        act = InstanceActivator(ident, woke.set)
        try:
            self.assertTrue(signal_existing_instance(ident))
            self.assertTrue(woke.wait(timeout=2.0))
        finally:
            act.close()

    def test_prefs_cross_process_lock_preserves_keys(self):
        from xueji.prefs import load_prefs, record_recent_played, save_prefs
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'library.sqlite3')
            try:
                save_prefs(store, {'theme': 'dark'})
                record_recent_played(store, 11)
                save_prefs(store, {'player_volume': 88})
                data = load_prefs(store.path)
                self.assertEqual(data['theme'], 'dark')
                self.assertEqual(data['recent_played'], [11])
                self.assertEqual(data['player_volume'], 88)
            finally:
                store.close()

    def test_store_sql_sort_pagination_parity_and_fts5_search_index(self):
        from xueji.catalog_service import enrich_videos, sort_videos
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            store = Store(base / 'library.sqlite3')
            try:
                sid = store.add_source('Disk', str(base / 'src'))
                entries = [
                    ScanEntry(
                        f'Unit{i % 5}/Lesson_{550 - i:03d}_{"入门教学" if i % 7 == 0 else "Python"}.mp4',
                        100 + (i * 37) % 900,
                        float(1000 + (i * 13) % 500),
                        float(10 + (i * 17) % 300),
                        1920,
                        1080,
                    )
                    for i in range(520)
                ]
                store.apply_scan(sid, entries)
                all_base = store.videos()
                vids = [r['id'] for r in all_base]
                for idx in range(0, 60, 3):
                    store.set_like_count((idx % 5) + 1, vid=vids[idx])
                for idx in range(0, 40, 2):
                    for _ in range((idx % 4) + 1):
                        store.record_video_open(vids[idx])
                store.add_milk_log(vids[5], position=12.0, note='甜牛奶笔记')
                store.add_milk_log(vids[5], position=24.0, note='第二杯')
                store.add_milk_log(vids[9], position=3.0, note='milk note')
                store.set_notes(vids[12], '深度学习特殊标记词')
                store.set_video_tags(vids[15], ['精选标签'])

                # Verify SQL sorting + OFFSET/LIMIT matches Python enrich_videos + sort_videos across every sort key
                baseline = enrich_videos(store, store.videos())
                for sort_key in ('name', 'name_only', 'favorite', 'opens', 'size', 'modified', 'duration', 'milk'):
                    for desc in (False, True):
                        if sort_key in ('name_only', 'favorite') and desc:
                            continue
                        py_sorted = list(baseline)
                        if sort_key == 'favorite':
                            py_sorted.sort(key=lambda r: (-r['favorite'], r['name'].casefold()))
                        elif sort_key == 'name_only':
                            py_sorted.sort(key=lambda r: r['name'].casefold())
                        else:
                            sort_videos(py_sorted, sort_key, desc)
                        expected_slice = [r['id'] for r in py_sorted[20:70]]

                        sql_rows, total = store.videos(sort=sort_key, sort_desc=desc, limit=50, offset=20, with_total=True)
                        self.assertEqual(total, 520)
                        self.assertEqual([r['id'] for r in sql_rows], expected_slice, (sort_key, desc))

                # Build & test FTS5 trigram sidecar (<db>.search.sqlite3), incremental updates, and offline safety
                for kw in ('入门教', '特殊标记', '精选标', 'lesson_05'):
                    fts_hits = {r['id'] for r in store.videos(query=kw)}
                    idx_ref = store._search_index
                    store._search_index = None
                    try:
                        like_hits = {r['id'] for r in store.videos(query=kw)}
                    finally:
                        store._search_index = idx_ref
                    self.assertEqual(fts_hits, like_hits, kw)

                self.assertTrue((base / 'library.search.sqlite3').is_file())
                with patch('os.scandir', side_effect=AssertionError('disk scan')), \
                        patch('pathlib.Path.is_file', side_effect=AssertionError('file probe')), \
                        patch('pathlib.Path.is_dir', side_effect=AssertionError('dir probe')):
                    self.assertEqual(len(store.videos(query='特殊标记')), 1)

                store.set_notes(vids[12], '')
                self.assertEqual(store.videos(query='特殊标记'), [])
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
