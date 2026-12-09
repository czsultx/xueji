import importlib.util
import tempfile
import unittest
import sqlite3
from pathlib import Path


class ImplementationExists(unittest.TestCase):
    def test_catalog_module_exists(self):
        self.assertIsNotNone(importlib.util.find_spec('xueji'), '尚未实现本地资料库')


if importlib.util.find_spec('xueji'):
    from xueji.store import Store
    from xueji.scanner import scan, ScanCancelled
    from xueji.paths import resolve_video

    class LibraryTests(unittest.TestCase):
        def setUp(self):
            self.temp = tempfile.TemporaryDirectory()
            self.base = Path(self.temp.name)
            self.root = self.base / '学习盘'
            (self.root / 'Python').mkdir(parents=True)
            (self.root / 'Python' / '01 基础.mp4').write_bytes(b'video')
            (self.root / 'Python' / '02 项目.MKV').write_bytes(b'video2')
            (self.root / '说明.txt').write_text('ignore', encoding='utf8')
            self.store = Store(self.base / 'data' / 'library.sqlite3')
            self.source = self.store.add_source('学习盘', str(self.root))

        def tearDown(self):
            self.store.close()
            self.temp.cleanup()

        def load(self):
            return self.store.apply_scan(self.source, scan(self.root))

        def test_import_is_recursive_relative_and_idempotent(self):
            self.load()
            rows = self.store.videos()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]['relative_path'], 'Python/01 基础.mp4')
            original = [r['id'] for r in rows]
            self.load()
            self.assertEqual([r['id'] for r in self.store.videos()], original)

        def test_update_preserves_metadata_and_marks_missing(self):
            self.load()
            video = self.store.videos()[0]
            self.store.edit_video(video['id'], ['Python', '入门', 'Python'], '变量知识', '在学')
            topic = self.store.add_collection('学习路线')
            self.store.add_to_collection(topic, [video['id']])
            (self.root / video['relative_path']).unlink()
            self.load()
            saved = self.store.video(video['id'])
            self.assertEqual(saved['tags'], ['Python', '入门'])
            self.assertEqual(saved['notes'], '变量知识')
            self.assertEqual(saved['state'], '在学')
            self.assertEqual(saved['missing'], 1)
            self.assertEqual(self.store.videos(collection_id=topic)[0]['id'], video['id'])

        def test_offline_catalog_remains_editable_after_restart(self):
            self.load()
            self.root.rename(self.base / 'unplugged')
            with self.assertRaises(OSError):
                scan(self.root)
            self.store.close()
            self.store = Store(self.base / 'data' / 'library.sqlite3')
            self.assertEqual(len(self.store.videos()), 2)
            self.assertTrue(all(not r['missing'] for r in self.store.videos()))
            vid = self.store.videos()[0]['id']
            self.store.edit_video(vid, ['离线整理'], '无需硬盘', '已学')
            self.assertEqual(self.store.videos(query='无需硬盘')[0]['id'], vid)

        def test_cancelled_scan_leaves_catalog_unchanged(self):
            self.load()
            with self.assertRaises(ScanCancelled):
                scan(self.root, cancelled=lambda: True)
            self.assertTrue(all(not r['missing'] for r in self.store.videos()))

        def test_search_filters_and_batch_tags(self):
            self.load()
            ids = [r['id'] for r in self.store.videos()]
            self.store.add_tags(ids, ['编程', '复习'])
            self.store.set_state(ids, '在学')
            self.assertEqual(len(self.store.videos(tag='编程', state='在学')), 2)
            self.assertEqual(len(self.store.videos(query='项目', folder='Python')), 1)
            self.assertEqual(len(self.store.videos(query='复习')), 2)
            self.assertEqual(len(self.store.videos(folder='Pyth')), 0)

        def test_collection_order_cross_source_and_removal(self):
            self.load()
            other = self.base / 'second'
            other.mkdir()
            (other / 'advanced.mp4').write_bytes(b'x')
            sid = self.store.add_source('另一个盘', str(other))
            self.store.apply_scan(sid, scan(other))
            ids = [r['id'] for r in self.store.videos()]
            tid = self.store.add_collection('专题')
            self.store.add_to_collection(tid, ids + ids)
            self.store.move_in_collection(tid, ids[-1], -1)
            self.assertEqual([v['id'] for v in self.store.videos(collection_id=tid)], [ids[0], ids[2], ids[1]])
            self.store.remove_from_collection(tid, [ids[0]])
            self.assertEqual(len(self.store.videos()), 3)
            self.assertEqual(len(self.store.videos(collection_id=tid)), 2)

        def test_remap_root_and_relink_preserve_record(self):
            self.load()
            vid = self.store.videos()[0]['id']
            newroot = self.base / 'new-drive'
            self.root.rename(newroot)
            self.store.update_source(self.source, '新盘符', str(newroot))
            self.assertTrue(resolve_video(str(newroot), self.store.video(vid)['relative_path']).is_file())
            newfile = newroot / 'Python' / 'renamed.mp4'
            (newroot / self.store.video(vid)['relative_path']).rename(newfile)
            self.store.relink_video(vid, 'Python/renamed.mp4')
            self.assertEqual(self.store.video(vid)['name'], 'renamed.mp4')

        def test_paths_reject_escape_absolute_and_streams(self):
            for path in ['../secret.mp4', 'C:/secret.mp4', '/secret.mp4', 'x/../../secret', 'x.mp4:stream', '..\\secret']:
                with self.subTest(path=path), self.assertRaises(ValueError):
                    resolve_video(str(self.root), path)

        def test_backups_restore_and_preserve_pre_restore_copy(self):
            self.load()
            vid = self.store.videos()[0]['id']
            self.store.edit_video(vid, ['备份标签'], '原笔记', '在学')
            backup = self.base / 'export.xueji'
            self.store.backup(backup)
            self.store.edit_video(vid, [], '新笔记', '已学')
            before = self.store.restore(backup)
            self.assertTrue(Path(before).is_file())
            self.assertEqual(self.store.video(vid)['notes'], '原笔记')
            recovered = Store(before)
            self.assertEqual(recovered.video(vid)['notes'], '新笔记')
            recovered.close()

        def test_invalid_backup_does_not_replace_data(self):
            self.load()
            bad = self.base / 'bad.xueji'
            bad.write_bytes(b'not a database')
            with self.assertRaises(ValueError):
                self.store.restore(bad)
            self.assertEqual(len(self.store.videos()), 2)

        def test_backup_with_blob_tag_is_rejected_before_replacing_data(self):
            self.load()
            vid = self.store.videos()[0]['id']
            self.store.edit_video(vid, ['正常标签'], '保留笔记', '在学')
            backup = self.base / 'bad-type.xueji'
            self.store.backup(backup)
            with sqlite3.connect(backup) as bad:
                bad.execute('UPDATE tags SET tag=?', (sqlite3.Binary(b'bad'),))
            bad.close()
            with self.assertRaises(ValueError):
                self.store.restore(backup)
            self.assertEqual(self.store.videos()[0]['tags'], ['正常标签'])
            self.assertEqual(self.store.video(vid)['notes'], '保留笔记')

        def test_backup_with_invalid_numeric_field_is_rejected(self):
            self.load()
            backup = self.base / 'bad-size.xueji'
            self.store.backup(backup)
            with sqlite3.connect(backup) as bad:
                bad.execute('UPDATE videos SET size=?', ('oops',))
            bad.close()
            with self.assertRaises(ValueError):
                self.store.restore(backup)
            self.assertEqual(len(self.store.videos()), 2)

        def test_source_delete_only_removes_catalog(self):
            self.load()
            self.store.delete_source(self.source)
            self.assertEqual(self.store.videos(), [])
            self.assertTrue((self.root / 'Python' / '01 基础.mp4').is_file())

        def test_favorites_persist_and_survive_scan_and_backup(self):
            self.load()
            ids = [r['id'] for r in self.store.videos()]
            self.store.set_favorite(ids, True)
            self.store.set_favorite([ids[1]], False)
            self.load()
            self.assertEqual([v['id'] for v in self.store.videos(favorite=True)], [ids[0]])
            self.assertTrue(self.store.video(ids[0])['favorite'])
            backup = self.base / 'favorites.xueji'
            self.store.backup(backup)
            self.store.set_favorite(ids, False)
            self.store.restore(backup)
            self.store.close()
            self.store = Store(self.base / 'data' / 'library.sqlite3')
            self.assertEqual(len(self.store.videos(favorite=True)), 1)
            self.store.delete_videos([ids[0]])
            self.assertEqual(self.store.videos(favorite=True), [])

        def test_v1_catalog_upgrade_and_v1_backup_restore(self):
            self.load()
            vid = self.store.videos()[0]['id']
            self.store.edit_video(vid, ['旧标签'], '旧笔记', '在学')
            self.store.db.execute('DROP TABLE IF EXISTS subtitles')
            self.store.db.execute('DROP TABLE IF EXISTS milk_logs')
            self.store.db.execute('DROP TABLE IF EXISTS video_like_bonus')
            self.store.db.execute('DROP TABLE IF EXISTS folder_like_bonus')
            self.store.db.execute('DROP TABLE IF EXISTS media_info')
            self.store.db.execute('DROP TABLE IF EXISTS video_opens')
            self.store.db.execute('DROP TABLE IF EXISTS folder_opens')
            self.store.db.execute('DROP TABLE IF EXISTS folder_marks')
            self.store.db.execute('DROP TABLE IF EXISTS folder_tags')
            self.store.db.execute('DROP TABLE IF EXISTS favorites')
            self.store.db.execute('DROP TABLE IF EXISTS directories')
            self.store.db.execute('DROP TABLE IF EXISTS thumbnails')
            self.store.db.execute('DROP TABLE IF EXISTS playback')
            self.store.db.execute('DROP TABLE IF EXISTS video_configs')
            self.store.db.execute('PRAGMA user_version=1')
            self.store.db.commit()
            legacy = self.base / 'v1.xueji'
            self.store.backup(legacy)
            self.store.close()
            self.store = Store(self.base / 'data' / 'library.sqlite3')
            from xueji.store import SCHEMA_VERSION
            self.assertEqual(self.store.db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(self.store.video(vid)['notes'], '旧笔记')
            self.store.set_favorite([vid], True)
            self.store.restore(legacy)
            self.assertEqual(self.store.videos(favorite=True), [])
            self.assertEqual(self.store.video(vid)['tags'], ['旧标签'])

if __name__ == '__main__':
    unittest.main()
