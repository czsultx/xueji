import json
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

from xueji.store import Store
from xueji.scanner import ScanEntry


class VideoConfigTests(unittest.TestCase):
    def test_v5_upgrade_and_restore_clears_markers(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'catalog.sqlite3'
            store = Store(path)
            sid = store.add_source('旧盘',str(Path(temp)/'absent'))
            store.apply_scan(sid,[ScanEntry('a.mp4',10,1)])
            vid = store.videos()[0]['id']
            store.close()
            with closing(sqlite3.connect(path)) as db:
                db.execute('DROP TABLE IF EXISTS subtitles')
                db.execute('DROP TABLE IF EXISTS milk_logs')
                db.execute('DROP TABLE IF EXISTS video_like_bonus')
                db.execute('DROP TABLE IF EXISTS folder_like_bonus')
                db.execute('DROP TABLE IF EXISTS media_info')
                db.execute('DROP TABLE IF EXISTS video_opens')
                db.execute('DROP TABLE IF EXISTS folder_opens')
                db.execute('DROP TABLE IF EXISTS folder_marks')
                db.execute('DROP TABLE IF EXISTS folder_tags')
                db.execute('DROP TABLE video_configs')
                db.execute('PRAGMA user_version=5')
                db.commit()
            archive = Path(temp)/'v5.xueji'
            archive.write_bytes(path.read_bytes())
            store = Store(path)
            try:
                store.save_markers(vid,[{'time':1,'title':'新的标记'}])
                store.restore(archive)
                self.assertEqual(store.markers(vid),[])
                self.assertIsNone(store.marker_config_path(vid))
                from xueji.store import SCHEMA_VERSION
                self.assertEqual(store.db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            finally:
                store.close()

    def test_independent_json_backup_and_reopen(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            store = Store(base/'catalog.sqlite3')
            try:
                sid = store.add_source('离线盘', str(base/'absent'))
                store.apply_scan(sid, [ScanEntry('a/同名.mp4',10,1), ScanEntry('b/同名.mp4',10,1)])
                first, second = store.videos()
                self.assertEqual(store.markers(first['id']), [])
                store.save_markers(first['id'], [{'time':12.5, 'title':'精彩片段'}])
                store.save_markers(second['id'], [{'time':30, 'title':'另一段'}])
                path = store.marker_config_path(first['id'])
                self.assertNotEqual(path, store.marker_config_path(second['id']))
                self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['markers'][0]['time'],12.5)
                archive = base/'saved.xueji'
                store.backup(archive)
                store.save_markers(first['id'], [])
                store.restore(archive)
                self.assertEqual(store.markers(first['id'])[0]['title'],'精彩片段')
                store.marker_config_path(first['id'])
                self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['markers'][0]['time'],12.5)
                store.close()
                store = Store(base/'catalog.sqlite3')
                self.assertEqual(store.markers(second['id'])[0]['time'],30)
                store.db.execute('UPDATE sources SET root=? WHERE id=?',(str(base/'new-drive'),sid))
                store.db.commit()
                self.assertEqual(store.marker_config_path(first['id']),path)
                store.delete_source(sid)
                sid2 = store.add_source('新盘',str(base/'another'))
                store.apply_scan(sid2,[ScanEntry('a/同名.mp4',10,1)])
                self.assertEqual(store.markers(store.videos()[0]['id']),[])
            finally:
                store.close()

    def test_validation_and_source_directory_protection(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            store = Store(base/'catalog.sqlite3')
            try:
                sid = store.add_source('测试',str(base/'absent'))
                store.apply_scan(sid,[ScanEntry('a.mp4',10,1)])
                vid = store.videos()[0]['id']
                for value in (-1, float('nan'), float('inf'), True):
                    with self.assertRaises(ValueError):
                        store.save_markers(vid,[{'time':value,'title':'错误'}])
                store.add_source('禁止写入',str(base/'video-configs'))
                with self.assertRaises(ValueError):
                    store.save_markers(vid,[{'time':1,'title':'标记'}])
                self.assertFalse((base/'video-configs').exists())
            finally:
                store.close()
