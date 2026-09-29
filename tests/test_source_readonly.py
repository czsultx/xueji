import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import io

import main

from xueji.scanner import scan
from xueji.store import Store


class SourceReadonlyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / 'originals'
        self.root.mkdir()
        self.video = self.root / 'lesson.mp4'
        self.video.write_bytes(b'original video content\x00\xff')
        self.store = Store(self.base / 'catalog' / 'library.sqlite3')
        self.sid = self.store.add_source('Originals', str(self.root))
        self.store.apply_scan(self.sid, scan(self.root))

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                for p in self.root.rglob('*') if p.is_file()}

    def test_all_catalog_mutations_leave_source_bytes_names_and_mtime_unchanged(self):
        before = self.snapshot()
        vid = self.store.videos()[0]['id']
        self.store.edit_video(vid, ['学习'], '笔记', '在学')
        self.store.add_tags([vid], ['复习'])
        self.store.set_state([vid], '已学')
        self.store.set_favorite([vid], True)
        topic = self.store.add_collection('专题')
        self.store.add_to_collection(topic, [vid])
        self.store.relink_video(vid, 'lesson.mp4')
        self.store.apply_scan(self.sid, scan(self.root))
        backup = self.base / 'archive.xueji'
        self.store.backup(backup)
        self.store.restore(backup)
        self.store.remove_from_collection(topic, [vid])
        self.store.delete_collection(topic)
        self.store.delete_videos([vid])
        self.store.delete_source(self.sid)
        self.assertEqual(before, self.snapshot())

    def test_backup_cannot_create_files_anywhere_in_source(self):
        before = self.snapshot()
        for destination in [self.root / 'archive.xueji', self.root / 'new-folder' / 'archive.xueji']:
            with self.subTest(destination=destination), self.assertRaises(ValueError):
                self.store.backup(destination)
        self.assertFalse((self.root / 'new-folder').exists())
        self.assertEqual(before, self.snapshot())

    def test_backup_never_overwrites_existing_files_even_with_archive_extension(self):
        destination = self.base / 'keep.xueji'
        destination.write_bytes(b'important unrelated file')
        with self.assertRaises((ValueError, FileExistsError)):
            self.store.backup(destination)
        self.assertEqual(destination.read_bytes(), b'important unrelated file')

    def test_backup_rejects_video_extension_outside_registered_sources(self):
        destination = self.base / 'outside.mp4'
        with self.assertRaises(ValueError):
            self.store.backup(destination)
        self.assertFalse(destination.exists())

    def test_store_cannot_initialize_over_existing_unrelated_empty_file(self):
        destination = self.base / 'original.sqlite3'
        destination.write_bytes(b'')
        with self.assertRaises(ValueError):
            other = Store(destination)
            other.close()
        self.assertEqual(destination.read_bytes(), b'')

    def test_selftest_report_cannot_overwrite_video_or_existing_file(self):
        existing = self.base / 'existing.json'
        existing.write_bytes(b'keep this file')
        for path in (self.video, existing):
            before = path.read_bytes()
            with patch('sys.argv', ['main.py', '--smoke-test', '--report', str(path)]), patch('sys.stderr', io.StringIO()):
                self.assertEqual(main.main(), 2)
            self.assertEqual(path.read_bytes(), before)

    def test_restore_uses_external_backup_folder_if_catalog_is_inside_source(self):
        nested = Store(self.root / 'appdata' / 'library.sqlite3')
        try:
            sid = nested.add_source('Whole disk', str(self.root))
            nested.apply_scan(sid, scan(self.root))
            archive = self.base / 'outside.xueji'
            nested.backup(archive)
            before = nested.restore(archive)
            self.assertEqual(before.parent, self.base)
            self.assertTrue(before.is_file())
            self.assertEqual(len(nested.videos()), 1)
        finally:
            nested.close()
