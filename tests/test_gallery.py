import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace

from xueji.app import Application
from xueji.store import Store
from xueji.scanner import ScanEntry


class GalleryTests(unittest.TestCase):
    def test_cards_select_favorite_navigate_and_toggle_details(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'catalog.sqlite3')
            sid = store.add_source('离线盘', str(Path(temp) / 'offline'))
            store.apply_scan(sid, [ScanEntry('course/a.mp4', 1, 0), ScanEntry('course/z.mp4', 1, 0)])
            root = tk.Tk()
            try:
                app = Application(root, store)
                root.update()
                self.assertTrue(hasattr(app, 'gallery'))
                app.navigate(f'source:{sid}')
                root.update()
                gallery = app.gallery
                gallery.choose(f'folder:{sid}:course', SimpleNamespace(state=0))
                app.activate_selection()
                self.assertEqual(app.scope['folder'], 'course')
                root.update()
                last = app.video_tree.get_children()[-1]
                gallery.choose(last, SimpleNamespace(state=0), favorite=True)
                self.assertEqual(app.video_tree.get_children()[0], last)
                self.assertTrue(store.video(int(last))['favorite'])
                self.assertFalse(app.details_visible)
                app.toggle_details()
                self.assertTrue(app.details_visible)
                app.toggle_details()
                app.toggle_view()
                self.assertTrue(app.video_tree.winfo_manager())
                app.toggle_view()
                self.assertTrue(gallery.winfo_manager())
                store.apply_scan(sid, [ScanEntry(f'course/{i:03}.mp4',1,0) for i in range(100)])
                app.refresh_all()
                last = app.video_tree.get_children()[-1]
                gallery.choose(last, SimpleNamespace(state=0))
                app.refresh_videos()
                root.update()
                self.assertGreater(gallery.canvas.yview()[0], .5)
                self.assertTrue(gallery.canvas.find_withtag('card:'+last))
            finally:
                root.destroy()
                store.close()
