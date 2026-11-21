import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace

from xueji.app import Application
from xueji.store import Store
from xueji.scanner import ScanEntry


class GalleryTests(unittest.TestCase):
    def test_real_double_click_after_card_redraw(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'library.sqlite3')
            sid = store.add_source('disk', temp)
            folder = 'Unit 1 [intro] {A}'
            store.apply_scan(sid, [ScanEntry(folder+'/first clip.mp4', 1, 0)])
            root = tk.Tk()
            try:
                app = Application(root, store)
                app.navigate(f'source:{sid}')
                root.update()
                canvas = app.gallery.canvas

                def double_click(start):
                    for timestamp in (start, start+80):
                        canvas.event_generate('<Motion>', x=65, y=85)
                        canvas.event_generate('<ButtonPress-1>', x=65, y=85, time=timestamp)
                        canvas.event_generate('<ButtonRelease-1>', x=65, y=85, time=timestamp+10)
                        root.update()

                double_click(1000)
                self.assertEqual(app.scope.get('folder'), folder)
                with patch.object(app, 'open_video') as play:
                    double_click(3000)
                    play.assert_called_once()
                    self.assertEqual(app.selected_ids(), [store.videos()[0]['id']])
            finally:
                root.destroy()
                store.close()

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
