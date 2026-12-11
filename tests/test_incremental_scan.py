"""Tests for fast new-folder discovery and scoped incremental folder scans."""
import gc
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from tools.make_icon import png
from xueji.dialogs import DiscoverFoldersDialog
from xueji.scanner import (
    ScanEntry,
    dedupe_folder_paths,
    discover_new_folders,
    resolve_source_folder,
    scan_subfolders,
)
from xueji.store import Store
from xueji.web_desktop import DesktopController


def _thumb():
    return png(256, 144, bytes([90, 170, 80, 255]) * (256 * 144))


def _wait_scan_done(ctrl, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = ctrl.handle('scan_status', {})
        if not st.get('running'):
            return st
        time.sleep(0.02)
    raise AssertionError('Timed out waiting for scan')


class IncrementalScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / 'library_disk'
        (self.root / 'Existing' / 'Unit1').mkdir(parents=True)
        (self.root / 'Sibling').mkdir(parents=True)

        self.v_exist = self.root / 'Existing' / 'Unit1' / 'lesson1.mp4'
        self.v_sib = self.root / 'Sibling' / 'keep.mp4'
        self.v_exist.write_bytes(b'existing-bytes')
        self.v_sib.write_bytes(b'sibling-bytes')

        self.db_path = self.base / 'library.sqlite3'
        self.store = Store(self.db_path)
        self.sid = self.store.add_source('课程库', str(self.root))

        st_e, st_s = self.v_exist.stat(), self.v_sib.stat()
        self.store.apply_scan(self.sid, [
            ScanEntry('Existing/Unit1/lesson1.mp4', st_e.st_size, st_e.st_mtime, 60.0, 1280, 720),
            ScanEntry('Sibling/keep.mp4', st_s.st_size, st_s.st_mtime, 90.0, 1920, 1080),
        ])
        vids = {v['name']: v for v in self.store.videos(source_id=self.sid)}
        self.vid_exist = vids['lesson1.mp4']['id']
        self.vid_sib = vids['keep.mp4']['id']
        self.store.edit_video(self.vid_exist, ['旧标签'], '保留笔记', '在学')
        self.store.add_like([self.vid_exist])
        self.store.set_thumbnail(vids['lesson1.mp4'], _thumb())
        self.store.save_playback(vids['lesson1.mp4'], 25.0, 60.0)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_discover_new_folders_nested_top_level_and_reappearing_missing(self):
        # Create new root-level folder with children AND new nested folder inside Existing
        (self.root / 'NewCourse' / 'Chapter1').mkdir(parents=True)
        (self.root / 'NewCourse' / 'Chapter2').mkdir(parents=True)
        (self.root / 'NewCourse' / 'Chapter1' / 'a.mp4').write_bytes(b'a')
        (self.root / 'Existing' / 'Unit2_New' / 'Deep').mkdir(parents=True)
        (self.root / 'Existing' / 'Unit2_New' / 'Deep' / 'b.mp4').write_bytes(b'b')
        # Add a previously missing=1 folder back on disk
        self.store.db.execute(
            "INSERT INTO directories(source_id,relative_path,missing) VALUES (?,'OldReturned',1)",
            (self.sid,),
        )
        self.store.db.commit()
        (self.root / 'OldReturned').mkdir()

        # Deep mode finds NewCourse (pruning Chapter1/2), Existing/Unit2_New (pruning Deep), and OldReturned
        res_deep = discover_new_folders(self.root, self.store.active_folders(self.sid))
        self.assertEqual(res_deep['folders'], ['Existing/Unit2_New', 'NewCourse', 'OldReturned'])

        # Top-level-only mode finds NewCourse and OldReturned without descending into Existing
        res_top = discover_new_folders(
            self.root, self.store.active_folders(self.sid), top_level_only=True
        )
        self.assertEqual(res_top['folders'], ['NewCourse', 'OldReturned'])

        # Scoped to base_folder='Existing'
        res_scoped = discover_new_folders(
            self.root, self.store.active_folders(self.sid), base_folder='Existing'
        )
        self.assertEqual(res_scoped['folders'], ['Existing/Unit2_New'])

    def test_resolve_and_dedupe_folder_paths(self):
        (self.root / 'Existing' / 'SubA').mkdir(parents=True)
        self.assertEqual(resolve_source_folder(self.root, str(self.root)), '')
        self.assertEqual(resolve_source_folder(self.root, str(self.root / 'Existing' / 'SubA')), 'Existing/SubA')
        self.assertEqual(resolve_source_folder(self.root, 'Existing/SubA/'), 'Existing/SubA')

        outside = self.base / 'outside_dir'
        outside.mkdir()
        with self.assertRaises(ValueError):
            resolve_source_folder(self.root, str(outside))
        with self.assertRaises(FileNotFoundError):
            resolve_source_folder(self.root, 'NoSuchFolder')
        with patch('xueji.scanner.has_reparse_component', return_value=True):
            with self.assertRaises(ValueError):
                resolve_source_folder(self.root, 'Existing/SubA')

        self.assertEqual(
            dedupe_folder_paths(['Existing/Unit1', 'existing', 'Sibling/', 'Existing/Unit1/Deep']),
            ['existing', 'Sibling'],
        )

    def test_scoped_folder_scan_preserves_siblings_and_unicode_paths(self):
        # Delete Sibling on disk! A scoped scan of Existing must NOT mark Sibling missing=1.
        self.v_sib.unlink()
        (self.root / 'Sibling').rmdir()

        # Modify Existing: add new video, remove old video in Unit1? Keep lesson1.mp4 and add lesson2.mp4
        v_new = self.root / 'Existing' / 'Unit2' / 'lesson2.mp4'
        v_new.parent.mkdir(parents=True)
        v_new.write_bytes(b'new-lesson')

        # Also add a non-ASCII Unicode cased folder + empty folder
        uni_folder = self.root / 'Straße课程' / '章节一'
        uni_folder.mkdir(parents=True)
        v_uni = uni_folder / 'clip.mp4'
        v_uni.write_bytes(b'uni-video')
        (self.root / 'EmptyDir').mkdir()

        snapshots = scan_subfolders(
            self.root,
            ['Existing', 'Existing/Unit2', 'Straße课程', 'EmptyDir'],
            cached_media=self.store.media_cache(self.sid),
        )
        # Existing/Unit2 was deduplicated into Existing
        self.assertEqual([f for f, _ in snapshots], ['EmptyDir', 'Existing', 'Straße课程'])

        summary = self.store.apply_folder_scans(self.sid, snapshots)
        self.assertEqual(summary['found'], 3)
        self.assertEqual(summary['new'], 2)
        self.assertEqual(summary['missing'], 0)
        self.assertEqual(len(summary['new_video_ids']), 2)

        # Sibling stayed untouched (missing == 0)
        sib_row = self.store.video(self.vid_sib)
        self.assertEqual(sib_row['missing'], 0)

        # Existing video preserved ID, metadata, thumbnail, playback
        ex_row = self.store.video(self.vid_exist)
        self.assertEqual(ex_row['tags'], ['旧标签'])
        self.assertEqual(ex_row['notes'], '保留笔记')
        self.assertEqual(ex_row['state'], '在学')
        self.assertEqual(ex_row['favorite'], 1)
        self.assertIsNotNone(self.store.thumbnail(self.vid_exist))
        self.assertAlmostEqual(self.store.playback(self.vid_exist)['position'], 25.0)

        # EmptyDir recorded in directories; Unicode folder scanned cleanly
        dirs = set(self.store.active_folders(self.sid))
        self.assertIn('EmptyDir', dirs)
        self.assertIn('Straße课程/章节一', dirs)

        # Remove clip.mp4 and rescan ONLY Straße课程 -> only clip.mp4 marked missing=1
        v_uni.unlink()
        snaps2 = scan_subfolders(self.root, ['Straße课程'])
        sum2 = self.store.apply_folder_scans(self.sid, snaps2)
        self.assertEqual(sum2['missing'], 1)
        self.assertEqual(self.store.video(self.vid_exist)['missing'], 0)
        self.assertEqual(self.store.video(self.vid_sib)['missing'], 0)

    def test_desktop_controller_incremental_scan_api_and_ui_checks(self):
        gc.collect()
        (self.root / 'BrandNew').mkdir()
        (self.root / 'BrandNew' / 'v.mp4').write_bytes(b'12345')

        ctrl = DesktopController(self.db_path)
        try:
            disc = ctrl.handle('scan_discover_new', {'source_id': self.sid})
            self.assertEqual(disc['folders'], ['BrandNew'])

            res = ctrl.handle('scan_resolve_folder', {
                'source_id': self.sid,
                'path': str(self.root / 'BrandNew'),
            })
            self.assertEqual(res['relative_path'], 'BrandNew')
            self.assertFalse(res['is_root'])

            start = ctrl.handle('scan_folders_start', {
                'source_id': self.sid,
                'folders': ['BrandNew'],
            })
            self.assertFalse(start['full_scan'])

            st = _wait_scan_done(ctrl)
            self.assertTrue(st['done'])
            self.assertIsNone(st['error'])
            self.assertTrue(st['partial'])
            self.assertEqual(st['summary']['new'], 1)
            self.assertEqual(st['summary']['folders'], ['BrandNew'])
        finally:
            ctrl.shutdown()

        # Verify UI JS files obey no-native-dialog rule and expose new operations
        ui_dir = Path(__file__).resolve().parents[1] / 'xueji' / 'desktop_ui'
        js = '\n'.join(
            p.read_text(encoding='utf-8')
            for p in [ui_dir / 'app.js', *sorted((ui_dir / 'modules').glob('*.js'))]
        )
        import re
        self.assertIsNone(re.search(r'\b(prompt|confirm|alert)\s*\(', js))
        for op in (
            'source_move_preview', 'source_move_start', 'source_move_status', 'source_move_cancel',
            'scan_discover_new', 'scan_resolve_folder', 'scan_folders_start',
        ):
            self.assertIn(op, js)

        # Verify DesktopBridge.pick_folder accepts directory kwarg cleanly
        from types import SimpleNamespace
        import sys
        from xueji.web_desktop import DesktopBridge
        fake_webview = SimpleNamespace(FileDialog=SimpleNamespace(OPEN=1, SAVE=2, FOLDER=3))
        seen_kwargs = {}

        def fake_dialog(*_args, **kwargs):
            seen_kwargs.update(kwargs)
            return [str(self.root / 'BrandNew')]

        gc.collect()
        bridge = DesktopBridge(DesktopController(self.db_path))
        try:
            bridge.window = SimpleNamespace(create_file_dialog=fake_dialog)
            with patch.dict(sys.modules, {'webview': fake_webview}):
                picked = bridge.pick_folder('选择', str(self.root))
            self.assertEqual(picked, str(self.root / 'BrandNew'))
            self.assertEqual(seen_kwargs.get('directory'), str(self.root))
        finally:
            bridge.controller.shutdown()

    def test_classic_discover_folders_dialog(self):
        (self.root / 'NewFolderA').mkdir()
        root_tk = tk.Tk()
        root_tk.withdraw()
        dlg = None
        try:
            with patch('xueji.dialogs.Form.finish'):
                dlg = DiscoverFoldersDialog(root_tk, self.store, self.sid)
            self.assertEqual(dlg.entries, ['NewFolderA'])
            dlg.submit()
            self.assertEqual(dlg.result, ['NewFolderA'])
        finally:
            dlg = None
            root_tk.destroy()
            gc.collect()


if __name__ == '__main__':
    unittest.main()
