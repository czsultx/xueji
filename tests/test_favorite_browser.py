import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from xueji.app import Application
from xueji.store import Store
from xueji.scanner import ScanEntry


class FavoriteBrowserTests(unittest.TestCase):
    def test_favorites_keep_source_and_folder_hierarchy_offline(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp)/'library.sqlite3')
            a = store.add_source('盘A', str(Path(temp)/'A'))
            b = store.add_source('盘B', str(Path(temp)/'B'))
            store.apply_scan(a, [ScanEntry(p,1,0) for p in ('课程/章节/a.mp4','课程/no.mp4','root.mp4')])
            store.apply_scan(b, [ScanEntry('课程/b.mp4',1,0)])
            ids = [v['id'] for v in store.videos() if v['name'] != 'no.mp4']
            store.set_favorite(ids, True)
            root = tk.Tk()
            root.withdraw()
            try:
                app = Application(root,store)
                with patch('os.scandir', side_effect=AssertionError('Offline only')):
                    app.navigate('favorites')
                    self.assertEqual(len(app.rows),0)
                    self.assertEqual(len(app.folder_rows),2)
                    app.navigate(f'favsource:{a}')
                    self.assertEqual([v['name'] for v in app.rows.values()],['root.mp4'])
                    app.navigate(f'favfolder:{a}:课程')
                    self.assertEqual(len(app.rows),0)
                    self.assertEqual(len(app.folder_rows),1)
                    app.navigate(f'favfolder:{a}:课程/章节')
                    self.assertEqual([v['name'] for v in app.rows.values()],['a.mp4'])
                    app.go_parent()
                    self.assertEqual(app.current_nav,f'favfolder:{a}:课程')
                    app.go_parent()
                    app.go_parent()
                    self.assertEqual(app.current_nav,'favorites')
                    app.search_var.set('a.mp4')
                    app.run_search()
                    self.assertEqual(len(app.folder_rows),1)
                    self.assertFalse(app.rows)
                    app.search_var.set('')
                    app.run_search()
                    app.navigate(f'favfolder:{b}:课程')
                    app.video_tree.selection_set(next(iter(app.rows)))
                    app.on_video_selection()
                    app.batch_favorite(False)
                    self.assertEqual(app.current_nav,'favorites')
                    self.assertEqual(len(app.folder_rows),1)
            finally:
                root.destroy()
                store.close()
