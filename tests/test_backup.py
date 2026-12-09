"""Comprehensive tests for xueji/backup.py security guards, validation, rollback, and legacy restore."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from xueji.scanner import ScanEntry
from xueji.store import SCHEMA, SCHEMA_VERSION, Store, TABLES, VERSION_TABLES


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.src = self.base / 'source_drive'
        self.src.mkdir()
        self.db_path = self.base / 'data' / 'library.sqlite3'
        self.db_path.parent.mkdir(parents=True)
        self.store = Store(self.db_path)
        self.sid = self.store.add_source('主盘', str(self.src))
        self.store.apply_scan(self.sid, [ScanEntry('Unit/a.mp4', 100, 10.0, 60.0, 1280, 720)])
        self.vid = self.store.videos()[0]['id']
        self.store.edit_video(self.vid, ['重点'], '原笔记', '在学')

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def _export(self, name='good.xueji'):
        dest = self.base / name
        self.store.backup(dest)
        return dest

    def test_self_restore_is_rejected(self):
        with self.assertRaises(ValueError):
            self.store.restore(self.db_path)

    def test_backup_rejects_bad_suffix_existing_and_source_location(self):
        with self.assertRaises(ValueError):
            self.store.backup(self.base / 'not_xueji.mp4')
        with self.assertRaises(ValueError):
            self.store.backup(self.src / 'inside.xueji')
        existing = self.base / 'exists.xueji'
        existing.write_bytes(b'old')
        with self.assertRaises(ValueError):
            self.store.backup(existing)
        self.assertEqual(existing.read_bytes(), b'old')

    def test_backup_partial_failure_cleans_up_destination(self):
        dest = self.base / 'partial.xueji'
        orig_connect = sqlite3.connect

        def flaky_connect(*args, **kwargs):
            if args and Path(args[0]) == dest:
                raise sqlite3.OperationalError('disk full')
            return orig_connect(*args, **kwargs)

        with patch('xueji.backup.sqlite3.connect', side_effect=flaky_connect):
            with self.assertRaises(sqlite3.OperationalError):
                self.store.backup(dest)
        self.assertFalse(dest.exists())

    def test_restore_rejects_trigger_and_view_injection(self):
        for kind, sql in (
            ('trigger', 'CREATE TRIGGER evil AFTER INSERT ON videos BEGIN SELECT 1; END'),
            ('view', 'CREATE VIEW evil_v AS SELECT 1'),
        ):
            bk = self._export(f'bad_{kind}.xueji')
            conn = sqlite3.connect(bk)
            try:
                conn.execute(sql)
                conn.commit()
            finally:
                conn.close()
            with self.assertRaises(ValueError, msg=kind):
                self.store.restore(bk)
            self.assertEqual(self.store.video(self.vid)['notes'], '原笔记')

    def test_restore_rejects_foreign_key_violation_and_unsupported_version(self):
        bk_fk = self._export('bad_fk.xueji')
        conn = sqlite3.connect(bk_fk)
        try:
            conn.execute('PRAGMA foreign_keys=OFF')
            conn.execute("INSERT INTO tags(video_id, tag) VALUES (999999, 'orphan')")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(ValueError):
            self.store.restore(bk_fk)

        bk_ver = self._export('bad_ver.xueji')
        conn = sqlite3.connect(bk_ver)
        try:
            conn.execute('PRAGMA user_version=999')
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(ValueError):
            self.store.restore(bk_ver)

    def test_restore_rejects_column_mismatch(self):
        bk = self._export('bad_col.xueji')
        conn = sqlite3.connect(bk)
        try:
            conn.execute('ALTER TABLE collections ADD COLUMN extra_col TEXT DEFAULT ""')
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(ValueError):
            self.store.restore(bk)

    def test_restore_immutable_fallback_when_readonly_wal_fails(self):
        bk = self._export('wal_ro.xueji')
        self.store.edit_video(self.vid, ['临时'], '被覆盖前', '已学')
        real_connect = sqlite3.connect
        calls = []

        def fail_first_ro(target, *args, **kwargs):
            if kwargs.get('uri') and 'immutable=1' not in str(target):
                calls.append('ro_failed')
                raise sqlite3.OperationalError('unable to open database file in WAL ro mode')
            if kwargs.get('uri') and 'immutable=1' in str(target):
                calls.append('immutable_ok')
            return real_connect(target, *args, **kwargs)

        with patch('xueji.backup.sqlite3.connect', side_effect=fail_first_ro):
            before = self.store.restore(bk)
        self.assertEqual(calls, ['ro_failed', 'immutable_ok'])
        self.assertTrue(before.is_file())
        self.assertEqual(self.store.video(self.vid)['notes'], '原笔记')

    def test_restore_failure_rolls_back_and_removes_pre_restore_copy(self):
        bk = self._export('rollback_src.xueji')
        created_before = []
        orig_backup = self.store.backup

        def spy_backup(dest):
            created_before.append(Path(dest))
            return orig_backup(dest)

        with patch.object(self.store, 'backup', side_effect=spy_backup):
            # Corrupt restore mid-write by injecting a unique constraint error inside a fake store db?
            # Easier: patch validate ok then simulate write error via a read-only trigger on self.store.db.
            self.store.db.execute(
                "CREATE TEMP TRIGGER fail_insert BEFORE INSERT ON videos BEGIN SELECT RAISE(ABORT, 'boom'); END"
            )
            try:
                with self.assertRaises(ValueError):
                    self.store.restore(bk)
            finally:
                self.store.db.execute('DROP TRIGGER IF EXISTS temp.fail_insert')
        self.assertEqual(len(created_before), 1)
        self.assertFalse(created_before[0].exists())
        self.assertEqual(self.store.video(self.vid)['notes'], '原笔记')

    def test_restore_legacy_v6_through_v11_backups(self):
        for version in (6, 7, 8, 9, 10, 11):
            bk = self.base / f'legacy_v{version}.xueji'
            conn = sqlite3.connect(bk)
            try:
                conn.executescript(SCHEMA)
                allowed = set(VERSION_TABLES[version])
                for tbl in list(TABLES):
                    if tbl not in allowed:
                        conn.execute(f'DROP TABLE IF EXISTS {tbl}')
                conn.execute(f'PRAGMA user_version={version}')
                conn.execute("INSERT INTO sources(id,name,root) VALUES (1,'旧盘',?)", (str(self.src),))
                conn.execute(
                    "INSERT INTO videos(id,source_id,relative_path,name,size,modified,missing,notes,state) "
                    "VALUES (10,1,'Unit/legacy.mp4','legacy.mp4',200,5.0,0,?,'未学')",
                    (f'来自 v{version}',),
                )
                conn.commit()
            finally:
                conn.close()
            before = self.store.restore(bk)
            self.assertTrue(before.is_file())
            vids = self.store.videos()
            self.assertEqual(len(vids), 1)
            self.assertEqual(vids[0]['notes'], f'来自 v{version}')


if __name__ == '__main__':
    unittest.main()
