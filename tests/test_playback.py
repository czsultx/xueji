import tempfile
import sqlite3
from contextlib import closing
from pathlib import Path
import unittest
from xueji.store import Store
from xueji.scanner import ScanEntry


class PlaybackStoreTests(unittest.TestCase):
    def test_v4_upgrade_and_restore(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'old.sqlite3'
            store = Store(path)
            sid = store.add_source('旧资料盘', str(Path(temp)/'absent'))
            store.apply_scan(sid, [ScanEntry('a.mp4',10,1)])
            video = store.videos()[0]
            store.set_notes(video['id'], '旧备注')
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
                db.execute('DROP TABLE playback')
                db.execute('DROP TABLE video_configs')
                db.execute('PRAGMA user_version=4')
                db.commit()
            archive = Path(temp)/'v4.xueji'
            archive.write_bytes(path.read_bytes())
            store = Store(path)
            try:
                from xueji.store import SCHEMA_VERSION
                self.assertEqual(store.db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
                self.assertEqual(store.video(video['id'])['notes'],'旧备注')
                store.save_playback(store.video(video['id']),25,100)
                store.restore(archive)
                self.assertIsNone(store.playback(video['id']))
                self.assertEqual(store.video(video['id'])['notes'],'旧备注')
            finally:
                store.close()

    def test_resume_backup_invalidation_and_deleted_video(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            store = Store(base/'catalog.sqlite3')
            try:
                sid = store.add_source('离线', str(base/'absent'))
                store.apply_scan(sid,[ScanEntry('a.mp4',10,1)])
                video = store.videos()[0]
                self.assertTrue(hasattr(store,'save_playback'))
                store.save_playback(video,42.5,100)
                self.assertEqual(store.playback(video['id'])['position'],42.5)
                archive=base/'progress.xueji'
                store.backup(archive)
                store.save_playback(video,75,100)
                store.restore(archive)
                self.assertEqual(store.playback(video['id'])['position'],42.5)
                with self.assertRaises(ValueError):
                    store.save_playback(video,float('nan'),100)
                store.apply_scan(sid,[ScanEntry('a.mp4',20,2)])
                self.assertIsNone(store.playback(video['id']))
                self.assertFalse(store.save_playback(video,50,100))
                store.delete_source(sid)
                self.assertFalse(store.save_playback(video,50,100))
            finally:
                store.close()
