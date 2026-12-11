"""Tests for xueji.source_move (merge, relocate, cross-volume copy, rollback, guards, and API)."""
import gc
from pathlib import Path
import json
import os
import shutil
import sqlite3
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from tools.make_icon import png
from xueji import source_move
from xueji.dialogs import MoveSourceDialog
from xueji.scanner import ScanEntry
from xueji.store import Store
from xueji.web_desktop import DesktopController


def _thumb():
    return png(256, 144, bytes([40, 130, 190, 255]) * (256 * 144))


def _wait_until(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = pred()
        if val:
            return val
        time.sleep(0.02)
    raise AssertionError('Timed out waiting for background task')


class SourceMoveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.src_a = self.base / 'code' / 'sygj'
        self.src_b = self.base / 'learn'
        (self.src_a / 'Sub' / 'Deep').mkdir(parents=True)
        (self.src_b / 'Existing' / 'Bucket').mkdir(parents=True)

        self.v1 = self.src_a / 'Sub' / 'Deep' / 'ep1.mp4'
        self.v2 = self.src_a / 'ep2.mp4'
        self.v_unindexed = self.src_a / 'Sub' / 'ep3_new.mp4'
        self.srt = self.src_a / 'Sub' / 'Deep' / 'ep1.srt'
        self.v1.write_bytes(b'video-one-payload')
        self.v2.write_bytes(b'video-two-payload')
        self.v_unindexed.write_bytes(b'video-three-unindexed')
        self.srt.write_text('1\n00:00:00,000 --> 00:00:02,000\nhi\n', encoding='utf-8')

        self.vb = self.src_b / 'Existing' / 'base.mp4'
        self.vb.write_bytes(b'base-video')

        self.db_dir = self.base / 'dbdata'
        self.db_dir.mkdir(parents=True)
        self.db_path = self.db_dir / 'library.sqlite3'
        self.store = Store(self.db_path)

        self.sid_a = self.store.add_source('sygj', str(self.src_a))
        self.sid_b = self.store.add_source('learn', str(self.src_b))

        st1, st2 = self.v1.stat(), self.v2.stat()
        self.store.apply_scan(self.sid_a, [
            ScanEntry('Sub/Deep/ep1.mp4', st1.st_size, st1.st_mtime, 95.0, 1280, 720),
            ScanEntry('ep2.mp4', st2.st_size, st2.st_mtime, 140.0, 1920, 1080),
        ])
        stb = self.vb.stat()
        self.store.apply_scan(self.sid_b, [
            ScanEntry('Existing/base.mp4', stb.st_size, stb.st_mtime, 60.0, 1280, 720),
        ])

        vids_a = {v['name']: v for v in self.store.videos(source_id=self.sid_a)}
        vids_b = {v['name']: v for v in self.store.videos(source_id=self.sid_b)}
        self.vid1 = vids_a['ep1.mp4']['id']
        self.vid2 = vids_a['ep2.mp4']['id']
        self.vidb = vids_b['base.mp4']['id']

        self.store.edit_video(self.vid1, ['重点', 'Python'], '需要二刷的章节', '在学')
        self.store.add_like([self.vid1])
        self.store.add_like([self.vid1])  # triggers video_like_bonus (favorite == 2)
        self.store.set_thumbnail(vids_a['ep1.mp4'], _thumb())
        self.store.save_playback(vids_a['ep1.mp4'], 37.5, 95.0)
        self.store.save_markers(self.vid1, [{'time': 15.0, 'title': '核心推导'}])
        self.store.record_video_open(self.vid1)
        self.store.record_video_open(self.vid1)
        self.milk = self.store.add_milk_log(self.vid1, position=15.0, note='移动前打卡')

        self.col_id = self.store.add_collection('跨盘学习路线')
        self.store.add_to_collection(self.col_id, [self.vidb, self.vid1])

        self.store.tag_folders([(self.sid_a, 'Sub/Deep')], ['目录标签'], replace=True)
        self.store.mark_folders([(self.sid_a, 'Sub/Deep')], 'pinned', True)
        self.store.add_like(folders=[(self.sid_a, 'Sub/Deep')])
        self.store.add_like(folders=[(self.sid_a, 'Sub/Deep')])  # folder_like_bonus == 2
        self.store.record_folder_open(self.sid_a, 'Sub/Deep')

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_merge_into_existing_source_subfolder_preserves_all_metadata_and_indexes_new_files(self):
        dest_parent = self.src_b / 'Existing' / 'Bucket'
        plan = source_move.plan_source_move(self.store, self.sid_a, str(dest_parent))
        self.assertTrue(plan['ok'], plan)
        self.assertEqual(plan['mode'], 'merge')
        self.assertEqual(plan['target_source_id'], self.sid_b)
        self.assertEqual(plan['dest_prefix'], 'Existing/Bucket/sygj')

        res = source_move.move_source(self.store, self.sid_a, str(dest_parent), auto_backup=True)
        self.assertTrue(res['ok'])
        self.assertEqual(res['mode'], 'merge')
        self.assertEqual(res['moved_videos'], 2)
        self.assertEqual(res['new_videos'], 1)
        self.assertTrue(res['backup_path'] and Path(res['backup_path']).is_file())
        self.assertEqual(res['cleanup_warning'], '')

        # Disk files moved including non-video .srt and unindexed video
        self.assertFalse(self.src_a.exists())
        new_root = dest_parent / 'sygj'
        self.assertTrue((new_root / 'Sub' / 'Deep' / 'ep1.mp4').is_file())
        self.assertTrue((new_root / 'Sub' / 'Deep' / 'ep1.srt').is_file())
        self.assertTrue((new_root / 'Sub' / 'ep3_new.mp4').is_file())

        # Old source removed; no duplicate videos
        self.assertEqual([s['id'] for s in self.store.sources()], [self.sid_b])
        with self.assertRaises(ValueError):
            self.store.source(self.sid_a)

        # All video metadata preserved with identical video_id
        v1 = self.store.video(self.vid1)
        self.assertEqual(v1['source_id'], self.sid_b)
        self.assertEqual(v1['relative_path'], 'Existing/Bucket/sygj/Sub/Deep/ep1.mp4')
        self.assertEqual(v1['tags'], ['重点', 'Python'])
        self.assertEqual(v1['notes'], '需要二刷的章节')
        self.assertEqual(v1['state'], '在学')
        self.assertEqual(v1['favorite'], 2)
        self.assertEqual(v1['opens'], 2)
        self.assertAlmostEqual(v1['duration'], 95.0)
        self.assertEqual((v1['width'], v1['height']), (1280, 720))
        self.assertIsNotNone(self.store.thumbnail(self.vid1))
        self.assertAlmostEqual(self.store.playback(self.vid1)['position'], 37.5)

        markers = self.store.markers(self.vid1)
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]['title'], '核心推导')
        doc_row = self.store.db.execute(
            'SELECT document FROM video_configs WHERE video_id=?', (self.vid1,)
        ).fetchone()
        doc = json.loads(doc_row[0])
        self.assertEqual(doc['source'], 'learn')
        self.assertEqual(doc['video'], 'Existing/Bucket/sygj/Sub/Deep/ep1.mp4')

        # Milk logs keep video_id link AND updated snapshot
        tl = self.store.milk_timeline(video_id=self.vid1)
        self.assertEqual(len(tl), 1)
        self.assertEqual(tl[0]['source_name'], 'learn')
        self.assertEqual(tl[0]['relative_path'], 'Existing/Bucket/sygj/Sub/Deep/ep1.mp4')

        # Collection order preserved
        col_vids = self.store.videos(collection_id=self.col_id)
        self.assertEqual([v['id'] for v in col_vids], [self.vidb, self.vid1])

        # Folder metadata migrated with dest_prefix
        meta = self.store.folder_metadata()
        deep_meta = meta.get((self.sid_b, 'existing/bucket/sygj/sub/deep'))
        self.assertIsNotNone(deep_meta)
        self.assertEqual(deep_meta['pinned'], 1)
        self.assertEqual(deep_meta['favorite'], 2)
        self.assertEqual(deep_meta['tags'], ['目录标签'])
        self.assertEqual(deep_meta['opens'], 1)

        # Unindexed video ep3_new.mp4 was auto-indexed under target source
        all_b = {v['relative_path'] for v in self.store.videos(source_id=self.sid_b)}
        self.assertIn('Existing/Bucket/sygj/Sub/ep3_new.mp4', all_b)

        # Search by notes & new folder prefix finds migrated video
        self.assertEqual([v['id'] for v in self.store.videos(query='二刷')], [self.vid1])
        self.assertEqual([v['id'] for v in self.store.videos(query='Bucket/sygj/Sub/Deep')], [self.vid1])

    def test_relocate_to_unindexed_directory_updates_source_root(self):
        new_parent = self.base / 'archive_outside'
        new_parent.mkdir(parents=True)

        plan = source_move.plan_source_move(self.store, self.sid_a, str(new_parent), 'renamed_sygj')
        self.assertTrue(plan['ok'], plan)
        self.assertEqual(plan['mode'], 'relocate')

        res = source_move.move_source(self.store, self.sid_a, str(new_parent), 'renamed_sygj', auto_backup=False)
        self.assertEqual(res['mode'], 'relocate')
        self.assertEqual(res['target_source_id'], self.sid_a)
        self.assertFalse(self.src_a.exists())
        self.assertTrue((new_parent / 'renamed_sygj' / 'Sub' / 'Deep' / 'ep1.mp4').is_file())
        self.assertEqual(Path(self.store.source(self.sid_a)['root']), (new_parent / 'renamed_sygj').resolve())
        self.assertIsNotNone(self.store.thumbnail(self.vid1))
        self.assertAlmostEqual(self.store.playback(self.vid1)['position'], 37.5)

    def test_cross_volume_copy_syncs_mtime_drift_and_reports_cleanup_warning(self):
        orig_copystat = shutil.copystat

        def drifted_copystat(src, dst, *args, **kwargs):
            orig_copystat(src, dst, *args, **kwargs)
            p = Path(dst)
            if p.is_file():
                st = p.stat()
                os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_500_000_000))

        # Patch _is_same_volume to False and simulate one locked leftover file on old source cleanup
        with patch('xueji.source_move._is_same_volume', return_value=False), \
             patch('xueji.source_move.shutil.copystat', side_effect=drifted_copystat), \
             patch('xueji.source_move._cleanup_old_source', return_value=[str(self.v2)]):
            res = source_move.move_source(self.store, self.sid_a, str(self.src_b), auto_backup=False)

        self.assertEqual(res['mode'], 'merge')
        self.assertEqual(res['leftover_count'], 1)
        self.assertIn('未能删除', res['cleanup_warning'])

        # Even with +1.5s mtime drift, thumbnail, playback, and media_info stay valid!
        v1 = self.store.video(self.vid1)
        self.assertIsNotNone(self.store.thumbnail(self.vid1))
        self.assertAlmostEqual(self.store.playback(self.vid1)['position'], 37.5)
        self.assertAlmostEqual(v1['duration'], 95.0)
        self.assertEqual((v1['width'], v1['height']), (1280, 720))

    def test_cross_volume_cancel_rolls_back_target_cleanly(self):
        calls = {'n': 0}

        def cancel_after_start():
            calls['n'] += 1
            return calls['n'] >= 4

        with patch('xueji.source_move._is_same_volume', return_value=False):
            with self.assertRaises(source_move.MoveCancelled):
                source_move.move_source(
                    self.store, self.sid_a, str(self.src_b),
                    auto_backup=False, cancelled=cancel_after_start,
                )

        # Original directory & DB are completely untouched; partial target cleaned up
        self.assertTrue(self.v1.is_file())
        self.assertFalse((self.src_b / 'sygj').exists())
        self.assertEqual(self.store.video(self.vid1)['source_id'], self.sid_a)
        self.assertEqual(len(self.store.sources()), 2)

    def test_preflight_guards_and_collision_suggestions(self):
        # 1. Offline source
        offline = self.base / 'missing_src'
        sid_off = self.store.add_source('离线盘', str(offline))
        self.assertFalse(source_move.plan_source_move(self.store, sid_off, str(self.src_b))['ok'])
        self.store.delete_source(sid_off)

        # 2. Drive root rejected
        drive_root = Path(self.src_a.anchor)
        sid_drv = self.store.add_source('盘根', str(drive_root))
        p_drv = source_move.plan_source_move(self.store, sid_drv, str(self.src_b), 'drv')
        self.assertFalse(p_drv['ok'])
        self.assertIn('分区根目录', p_drv['error'])
        self.store.delete_source(sid_drv)

        # 3. Same location / self / descendant rejected
        p_same = source_move.plan_source_move(self.store, self.sid_a, str(self.src_a.parent), 'sygj')
        self.assertFalse(p_same['ok'])
        p_self = source_move.plan_source_move(self.store, self.sid_a, str(self.src_a), 'inner')
        self.assertFalse(p_self['ok'])
        self.assertIn('自身', p_self['error'])

        # 4. DB dir overlap rejected
        p_db = source_move.plan_source_move(self.store, self.sid_a, str(self.db_dir), 'inside_db')
        self.assertFalse(p_db['ok'])
        self.assertIn('数据库', p_db['error'])

        # 5. Reparse point inside source rejected
        with patch('xueji.source_move.is_reparse_point', side_effect=lambda p: Path(p) == self.src_a):
            p_rep = source_move.plan_source_move(self.store, self.sid_a, str(self.src_b))
            self.assertFalse(p_rep['ok'])

        # 6. Nested child source inside source_root rejected
        sid_nested = self.store.add_source('子源', str(self.src_a / 'Sub'))
        p_nest = source_move.plan_source_move(self.store, self.sid_a, str(self.src_b))
        self.assertFalse(p_nest['ok'])
        self.assertIn('嵌套', p_nest['error'])
        self.store.delete_source(sid_nested)

        # 7. Insufficient disk space on cross-volume move
        with patch('xueji.source_move._is_same_volume', return_value=False), \
             patch('xueji.source_move.shutil.disk_usage', return_value=shutil._ntuple_diskusage(1000, 995, 5)):
            p_space = source_move.plan_source_move(self.store, self.sid_a, str(self.src_b))
            self.assertFalse(p_space['ok'])
            self.assertIn('空间不足', p_space['error'])

        # 8. Disk collision & catalog (missing=1) collision provide suggested_name
        (self.src_b / 'sygj').mkdir()
        p_col = source_move.plan_source_move(self.store, self.sid_a, str(self.src_b))
        self.assertFalse(p_col['ok'])
        self.assertTrue(p_col['conflict'])
        self.assertEqual(p_col['suggested_name'], 'sygj - 副本 (1)')

        # Add a missing=1 ghost catalog entry matching 'sygj - 副本 (1)/ghost.mp4'
        self.store.db.execute(
            "INSERT INTO videos(source_id,relative_path,name,size,modified,missing) VALUES (?,?,?,?,?,1)",
            (self.sid_b, 'sygj - 副本 (1)/ghost.mp4', 'ghost.mp4', 10, 1.0),
        )
        self.store.db.commit()
        p_col2 = source_move.plan_source_move(self.store, self.sid_a, str(self.src_b))
        self.assertEqual(p_col2['suggested_name'], 'sygj - 副本 (2)')

        # 9. Moving into parent of an existing source with colliding folder name offers suggested_name
        p_src_col = source_move.plan_source_move(self.store, self.sid_a, str(self.src_b.parent), 'learn')
        self.assertFalse(p_src_col['ok'])
        self.assertTrue(p_src_col['conflict'])
        self.assertEqual(p_src_col['suggested_name'], 'learn - 副本 (1)')

        # 10. Unrelated offline drive source is never probed and does not block preview
        used_drives = {self.src_a.drive.upper(), self.src_b.drive.upper()}
        other_drive = next(f'{ch}:' for ch in 'ZYXWVUTSRQPONMLKJIHGFEDCBA' if f'{ch}:' not in used_drives)
        sid_ext = self.store.add_source('外接离线盘', f'{other_drive}\\offline_media')
        real_is_dir = Path.is_dir
        real_exists = Path.exists

        def _guard_is_dir(p):
            if str(p).upper().startswith(other_drive):
                raise AssertionError(f'Unexpectedly probed unrelated drive: {p}')
            return real_is_dir(p)

        def _guard_exists(p):
            if str(p).upper().startswith(other_drive):
                raise AssertionError(f'Unexpectedly probed unrelated drive: {p}')
            return real_exists(p)

        with patch('pathlib.Path.is_dir', autospec=True, side_effect=_guard_is_dir), \
             patch('pathlib.Path.exists', autospec=True, side_effect=_guard_exists):
            p_ext = source_move.plan_source_move(self.store, self.sid_a, str(self.src_b), 'sygj_ok')
        self.assertTrue(p_ext['ok'], p_ext)
        self.store.delete_source(sid_ext)

    def test_desktop_controller_move_api_and_mutual_exclusion(self):
        gc.collect()
        ctrl = DesktopController(self.db_path)
        try:
            prev = ctrl.handle('source_move_preview', {
                'source_id': self.sid_a,
                'dest_parent': str(self.src_b),
            })
            self.assertTrue(prev['ok'])
            self.assertEqual(prev['mode'], 'merge')

            # Mutual exclusion: cannot move while scan is running
            with ctrl._scan_lock:
                ctrl._scan_state = {'running': True}
            with self.assertRaises(ValueError):
                ctrl.handle('source_move_start', {
                    'source_id': self.sid_a,
                    'dest_parent': str(self.src_b),
                })
            with ctrl._scan_lock:
                ctrl._scan_state = {'running': False}

            start_res = ctrl.handle('source_move_start', {
                'source_id': self.sid_a,
                'dest_parent': str(self.src_b),
                'auto_backup': False,
            })
            self.assertTrue(start_res['ok'])

            final_st = _wait_until(
                lambda: s if not (s := ctrl.handle('source_move_status', {})).get('running') else None
            )
            self.assertTrue(final_st['done'], final_st)
            self.assertIsNone(final_st['error'], final_st)
            self.assertEqual(final_st['result']['mode'], 'merge')
            self.assertEqual(final_st['result']['dest_prefix'], 'sygj')
        finally:
            ctrl.shutdown()

    def test_classic_move_source_dialog_preview_and_submit(self):
        root = tk.Tk()
        root.withdraw()
        dlg = None
        try:
            with patch('xueji.dialogs.Form.finish'):
                dlg = MoveSourceDialog(root, self.store, self.sid_a)
            dlg.dest_var.set(str(self.src_b))
            dlg.name_var.set('moved_sygj')
            plan = dlg.refresh_preview()
            self.assertTrue(plan['ok'])
            dlg.submit()
            self.assertEqual(dlg.result[0], str(self.src_b.resolve()))
            self.assertEqual(dlg.result[1], 'moved_sygj')
            self.assertTrue(dlg.result[2])
        finally:
            dlg = None
            root.destroy()
            gc.collect()


if __name__ == '__main__':
    unittest.main()
