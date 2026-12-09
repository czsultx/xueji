"""Unit tests for xueji/file_ops.py (copy/move, directory transfer, collisions, reparse guard, clipboard)."""
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from tools.make_icon import png
from xueji import file_ops
from xueji.scanner import ScanEntry
from xueji.store import Store


def _thumb():
    return png(256, 144, bytes([20, 120, 110, 255]) * (256 * 144))


def _fake_shell_transfer(_hwnd, cut, source, target):
    src = Path(source)
    dst = Path(target)
    if cut:
        shutil.move(str(src), str(dst))
    elif src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)
    return 0, False


class FileOpsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root_a = self.base / 'disk_a'
        self.root_b = self.base / 'disk_b'
        (self.root_a / 'Course' / 'Sub').mkdir(parents=True)
        (self.root_a / 'Target').mkdir(parents=True)
        (self.root_b / 'Archive').mkdir(parents=True)

        self.v1 = self.root_a / 'Course' / 'Sub' / 'ep1.mp4'
        self.v2 = self.root_a / 'Course' / 'ep2.mp4'
        self.v1.write_bytes(b'video-one-bytes')
        self.v2.write_bytes(b'video-two-bytes')

        self.store = Store(self.base / 'library.sqlite3')
        self.sid_a = self.store.add_source('A盘', str(self.root_a))
        self.sid_b = self.store.add_source('B盘', str(self.root_b))
        st1, st2 = self.v1.stat(), self.v2.stat()
        self.store.apply_scan(self.sid_a, [
            ScanEntry('Course/Sub/ep1.mp4', st1.st_size, st1.st_mtime, 90.0, 1280, 720),
            ScanEntry('Course/ep2.mp4', st2.st_size, st2.st_mtime, 120.0, 1920, 1080),
        ])
        vids = {v['name']: v for v in self.store.videos()}
        self.vid1 = vids['ep1.mp4']['id']
        self.store.edit_video(self.vid1, ['精选'], '重要笔记', '在学')
        self.store.add_like([self.vid1])
        self.store.set_thumbnail(vids['ep1.mp4'], _thumb())
        self.store.save_playback(vids['ep1.mp4'], 42.0, 90.0)
        self.store.tag_folders([(self.sid_a, 'Course/Sub')], ['子目录标签'], replace=True)
        self.store.mark_folders([(self.sid_a, 'Course/Sub')], 'pinned', True)
        self.store.record_folder_open(self.sid_a, 'Course/Sub')

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_move_directory_cross_source_preserves_video_and_folder_metadata(self):
        with patch('xueji.file_ops._shell_transfer', side_effect=_fake_shell_transfer):
            done = file_ops.transfer_paths(
                self.store, [self.root_a / 'Course'], True, self.sid_b, 'Archive', hwnd=0
            )
        self.assertEqual(done, 1)
        self.assertFalse((self.root_a / 'Course').exists())
        self.assertTrue((self.root_b / 'Archive' / 'Course' / 'Sub' / 'ep1.mp4').is_file())

        moved_v1 = self.store.video(self.vid1)
        self.assertEqual(moved_v1['source_id'], self.sid_b)
        self.assertEqual(moved_v1['relative_path'], 'Archive/Course/Sub/ep1.mp4')
        self.assertEqual(moved_v1['notes'], '重要笔记')
        self.assertEqual(moved_v1['tags'], ['精选'])
        self.assertGreaterEqual(moved_v1['favorite'], 1)
        self.assertIsNotNone(self.store.thumbnail(self.vid1))
        pb = self.store.playback(self.vid1)
        self.assertAlmostEqual(pb['position'], 42.0)

        meta = self.store.folder_metadata()
        sub_meta = meta.get((self.sid_b, 'archive/course/sub'))
        self.assertIsNotNone(sub_meta)
        self.assertEqual(sub_meta.get('pinned'), 1)
        self.assertEqual(sub_meta.get('tags'), ['子目录标签'])
        self.assertEqual(sub_meta.get('opens'), 1)

    def test_copy_collision_uses_incrementing_copy_suffix(self):
        with patch('xueji.file_ops._shell_transfer', side_effect=_fake_shell_transfer):
            file_ops.transfer_paths(self.store, [self.v2], False, self.sid_a, 'Target', hwnd=0)
            file_ops.transfer_paths(self.store, [self.v2], False, self.sid_a, 'Target', hwnd=0)
        names = sorted(p.name for p in (self.root_a / 'Target').iterdir())
        self.assertEqual(names, ['ep2 - 副本 (1).mp4', 'ep2.mp4'])
        archived = {v['relative_path'] for v in self.store.videos(source_id=self.sid_a, folder='Target')}
        self.assertEqual(archived, {'Target/ep2.mp4', 'Target/ep2 - 副本 (1).mp4'})

    def test_transfer_guards_reject_invalid_and_reparse_paths(self):
        # Cannot paste folder into itself
        with self.assertRaises(ValueError):
            file_ops.transfer_paths(self.store, [self.root_a / 'Course'], True, self.sid_a, 'Course/Sub')
        # Cannot move source root
        with self.assertRaises(ValueError):
            file_ops.transfer_paths(self.store, [self.root_a], True, self.sid_b, 'Archive')
        # Cannot pass parent + child together
        with self.assertRaises(ValueError):
            file_ops.transfer_paths(self.store, [self.root_a / 'Course', self.v2], False, self.sid_b, 'Archive')
        # Reparse source rejected
        with patch('xueji.file_ops.is_reparse_point', return_value=True):
            with self.assertRaises(ValueError):
                file_ops.transfer_paths(self.store, [self.v2], False, self.sid_b, 'Archive')
        # Reparse destination component rejected
        with patch('xueji.file_ops.has_reparse_component', return_value=True):
            with self.assertRaises(ValueError):
                file_ops.transfer_paths(self.store, [self.v2], False, self.sid_b, 'Archive')

    def test_paste_files_clears_clipboard_on_partial_cut_failure(self):
        other = self.root_a / 'Course' / 'ep3.mp4'
        other.write_bytes(b'video-three')
        call_count = {'n': 0}

        def fail_second(hwnd, cut, source, target):
            call_count['n'] += 1
            if call_count['n'] == 2:
                return 1, False
            return _fake_shell_transfer(hwnd, cut, source, target)

        with patch('xueji.file_ops.clipboard_files', return_value=([self.v2, other], True)), \
             patch('xueji.file_ops._shell_transfer', side_effect=fail_second), \
             patch('xueji.file_ops.clear_clipboard') as clear_mock:
            with self.assertRaises(OSError):
                file_ops.paste_files(self.store, self.sid_b, 'Archive', hwnd=0)
        clear_mock.assert_called_once()
        self.assertTrue((self.root_b / 'Archive' / 'ep2.mp4').is_file())
        self.assertTrue(other.is_file())


if __name__ == '__main__':
    unittest.main()
