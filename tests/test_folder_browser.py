from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from xueji.scanner import scan, ScanResult, ScanEntry
from xueji.store import Store
from xueji.app import Application


class FolderBrowserTests(unittest.TestCase):
    def test_favorites_lead_current_folder_and_preserve_topic_order(self):
        self.store.delete_source(self.sid)
        self.sid = self.store.add_source('排序测试', str(self.source))
        self.store.apply_scan(self.sid, ScanResult([
            ScanEntry('课程A/a.mp4', 1, 0), ScanEntry('课程A/z.mp4', 1, 0),
            ScanEntry('课程A/m.mp4', 1, 0)], ['课程A', '课程A/子目录']))
        ids = {v['name']: str(v['id']) for v in self.store.videos(source_id=self.sid)}
        root = tk.Tk()
        root.withdraw()
        try:
            app = Application(root, self.store)
            app.navigate(f'folder:{self.sid}:课程A')
            app.video_tree.selection_set(ids['z.mp4'])
            app.on_video_selection()
            app.favorite_button.invoke()
            folder = f'folder:{self.sid}:课程A/子目录'
            self.assertEqual(app.video_tree.get_children(), (ids['z.mp4'], folder, ids['a.mp4'], ids['m.mp4']))
            self.assertEqual(app.selected_ids(), [int(ids['z.mp4'])])
            app.sort_by('name')
            app.sort_by('name')
            self.assertEqual(app.video_tree.get_children(), (ids['z.mp4'], folder, ids['m.mp4'], ids['a.mp4']))
            app.sort_by('name')
            app.batch_favorite(False)
            self.assertEqual(app.video_tree.get_children(), (folder, ids['a.mp4'], ids['m.mp4'], ids['z.mp4']))
            app.video_tree.selection_set([ids['z.mp4'], ids['m.mp4']])
            app.batch_favorite(True)
            self.assertEqual(app.video_tree.get_children(), (ids['m.mp4'], ids['z.mp4'], folder, ids['a.mp4']))
            self.store.mark_folders([(self.sid, '课程A/子目录')], 'favorite', True)
            app.refresh_all()
            self.assertEqual(app.video_tree.get_children()[0], folder)
            self.store.mark_folders([(self.sid, '课程A/子目录')], 'favorite', False)
            self.store.mark_folders([(self.sid, '课程A/子目录')], 'pinned', True)
            app.refresh_all()
            self.assertEqual(app.video_tree.get_children()[0], folder)
            topic = self.store.add_collection('顺序')
            self.store.add_to_collection(topic, [int(ids[n]) for n in ('a.mp4', 'z.mp4', 'm.mp4')])
            app.refresh_all()
            app.navigate(f'collection:{topic}')
            self.assertEqual(app.video_tree.get_children(), (ids['a.mp4'], ids['z.mp4'], ids['m.mp4']))
        finally:
            root.destroy()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.source = self.base / 'EPAN'
        for name in ('课程A/章节1', '课程B', '课程C'):
            (self.source / name).mkdir(parents=True)
        (self.source / '课程A' / '基础.mp4').write_bytes(b'video')
        (self.source / '课程A' / '章节1' / '进阶.mp4').write_bytes(b'video')
        (self.source / '课程B' / '案例.mp4').write_bytes(b'video')
        self.store = Store(self.base / 'library.sqlite3')
        self.sid = self.store.add_source('EPAN', str(self.source))
        self.store.apply_scan(self.sid, scan(self.source))

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_scan_archives_empty_folders_and_children_without_accessing_disk(self):
        self.source.rename(self.base / 'offline')
        with patch('os.scandir', side_effect=AssertionError('Must use archive')):
            self.assertEqual([f['name'] for f in self.store.child_folders(self.sid)], ['课程A', '课程B', '课程C'])
            self.assertEqual(self.store.videos(source_id=self.sid, recursive=False), [])
            self.assertEqual([v['name'] for v in self.store.videos(source_id=self.sid, folder='课程A', recursive=False)], ['基础.mp4'])
            self.assertEqual([f['name'] for f in self.store.child_folders(self.sid, '课程A')], ['章节1'])

    def test_folder_snapshot_roundtrips_in_backup(self):
        archive = self.base / 'folders.xueji'
        self.store.backup(archive)
        self.store.delete_source(self.sid)
        self.store.restore(archive)
        self.assertIn('课程C', self.store.folders(self.sid))

    def test_v2_upgrade_and_restore_infers_folders_from_video_paths(self):
        self.store.db.execute('DROP TABLE IF EXISTS subtitles')
        self.store.db.execute('DROP TABLE IF EXISTS milk_logs')
        self.store.db.execute('DROP TABLE IF EXISTS video_like_bonus')
        self.store.db.execute('DROP TABLE IF EXISTS folder_like_bonus')
        self.store.db.execute('DROP TABLE IF EXISTS media_info')
        self.store.db.execute('DROP TABLE IF EXISTS video_opens')
        self.store.db.execute('DROP TABLE IF EXISTS folder_opens')
        self.store.db.execute('DROP TABLE IF EXISTS folder_marks')
        self.store.db.execute('DROP TABLE IF EXISTS folder_tags')
        self.store.db.execute('DROP TABLE IF EXISTS directories')
        self.store.db.execute('DROP TABLE IF EXISTS thumbnails')
        self.store.db.execute('DROP TABLE IF EXISTS playback')
        self.store.db.execute('DROP TABLE IF EXISTS video_configs')
        self.store.db.execute('PRAGMA user_version=2')
        self.store.db.commit()
        legacy = self.base / 'v2.xueji'
        self.store.backup(legacy)
        self.store.close()
        self.store = Store(self.base / 'library.sqlite3')
        from xueji.store import SCHEMA_VERSION
        self.assertEqual(self.store.db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
        self.assertIn('课程A/章节1', self.store.folders(self.sid))
        self.store.restore(legacy)
        self.assertIn('课程B', self.store.folders(self.sid))

    def test_center_folder_navigation_and_video_actions_are_separated(self):
        root = tk.Tk()
        root.withdraw()
        try:
            app = Application(root, self.store)
            app.navigate(f'source:{self.sid}')
            self.assertEqual(len(app.video_tree.get_children()), 3)
            folder_row = f'folder:{self.sid}:课程A'
            app.video_tree.selection_set(folder_row)
            app.on_video_selection()
            self.assertEqual(app.selected_ids(), [])
            app.activate_selection()
            self.assertEqual(app.scope.get('folder'), '课程A')
            self.assertEqual(len(app.video_tree.get_children()), 2)
            app.go_parent()
            self.assertNotIn('folder', app.scope)
            self.assertEqual(len(app.video_tree.get_children()), 3)
            app.search_var.set('进阶')
            app.run_search()
            self.assertEqual(len(app.video_tree.get_children()), 1)
            self.assertEqual(next(iter(app.rows.values()))['name'], '进阶.mp4')
        finally:
            root.destroy()

    def test_case_only_rename_with_new_subfolder_keeps_navigation_consistent(self):
        self.store.apply_scan(self.sid, ScanResult([ScanEntry('foo/a.mp4', 1, 0)], ['foo']))
        self.store.apply_scan(self.sid, ScanResult([ScanEntry('Foo/a.mp4', 1, 0), ScanEntry('Foo/sub/b.mp4', 1, 0)], ['Foo', 'Foo/sub']))
        self.assertIn('foo/sub', self.store.folders(self.sid))
        root = tk.Tk()
        root.withdraw()
        try:
            app = Application(root, self.store)
            app.navigate(f'folder:{self.sid}:foo/sub')
            self.assertEqual([row['name'] for row in app.rows.values()], ['b.mp4'])
        finally:
            root.destroy()
