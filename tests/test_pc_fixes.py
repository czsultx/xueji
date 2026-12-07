"""Regression tests for PC bug fixes and performance/UI enhancements."""
from pathlib import Path
import sqlite3
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from xueji.app import Application
from xueji.duplicates import candidates
from xueji.duplicate_ui import DuplicateWindow
from xueji.file_ops import catalog_transfer
from xueji.gallery import Gallery
from xueji.recycle import remove_candidate
from xueji.scanner import ScanEntry, scan
from xueji.store import Store


class PCFixesTests(unittest.TestCase):
    def test_like_count_menu_uses_root_parent_not_destroyed_menu(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'library.sqlite3')
            sid = store.add_source('disk', str(Path(temp) / 'src'))
            store.apply_scan(sid, [ScanEntry('a.mp4', 10, 1.0)])
            vid = store.videos()[0]['id']
            root = tk.Tk()
            root.withdraw()
            try:
                app = Application(root, store)
                ephemeral = tk.Menu(root, tearoff=False)
                app.add_like_count_menu(ephemeral, vid=vid)
                seen_parents = []

                def fake_askinteger(title, prompt, **kwargs):
                    seen_parents.append(kwargs.get('parent'))
                    return 5

                ephemeral.destroy()
                with patch('tkinter.simpledialog.askinteger', side_effect=fake_askinteger):
                    # Invoke the custom count menu command logic safely via a fresh menu
                    m2 = tk.Menu(root, tearoff=False)
                    app.add_like_count_menu(m2, vid=vid)
                    m2.invoke(1)
                    m2.destroy()
                self.assertEqual(seen_parents, [root])
                self.assertEqual(store.is_favorite(vid), 5)
            finally:
                root.destroy()
                store.close()

    def test_scan_skips_unreadable_subdir_and_reuses_media_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / 'ok').mkdir()
            (base / 'locked').mkdir()
            clip = base / 'ok' / 'lesson.mp4'
            clip.write_bytes(b'dummy')
            st = clip.stat()
            real_scandir = __import__('os').scandir

            def guarded_scandir(path):
                if Path(path).name == 'locked':
                    raise PermissionError('Access denied')
                return real_scandir(path)

            cached = {('ok/lesson.mp4', st.st_size, st.st_mtime): (123.4, 1920, 1080)}
            with patch('xueji.scanner.os.scandir', side_effect=guarded_scandir), \
                    patch('xueji.scanner.media_entry', side_effect=AssertionError('Should reuse cached media_info')):
                res = scan(base, cached_media=cached)
            self.assertEqual(len(res), 1)
            self.assertEqual(res.skipped, 1)
            self.assertEqual((res[0].duration, res[0].width, res[0].height), (123.4, 1920, 1080))

    def test_catalog_transfer_preserves_metadata_with_case_and_missing_collision(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            src_root = base / 'DiskA'
            (src_root / 'old').mkdir(parents=True)
            (src_root / 'new').mkdir(parents=True)
            moved_file = src_root / 'new' / 'clip.mp4'
            moved_file.write_bytes(b'video bytes')
            st = moved_file.stat()

            store = Store(base / 'library.sqlite3')
            try:
                # Register root with lowercase drive letter to verify .resolve() match
                raw_root = str(src_root)
                lower_root = raw_root[0].lower() + raw_root[1:]
                sid = store.add_source('DiskA', lower_root)
                store.apply_scan(sid, [
                    ScanEntry('old/clip.mp4', st.st_size, st.st_mtime, 10.0, 1280, 720),
                    ScanEntry('new/clip.mp4', 1, 1.0, 1.0, 640, 360),
                ])
                old_vid = next(v['id'] for v in store.videos() if v['relative_path'] == 'old/clip.mp4')
                new_stale = next(v['id'] for v in store.videos() if v['relative_path'] == 'new/clip.mp4')
                store.edit_video(old_vid, ['重点'], '核心笔记', '在学')
                store.set_like_count(3, vid=old_vid)
                with store.db:
                    store.db.execute('UPDATE videos SET missing=1 WHERE id=?', (new_stale,))

                catalog_transfer(store, src_root / 'old' / 'clip.mp4', moved_file, sid, src_root, moved=True)
                updated = store.video(old_vid)
                self.assertEqual(updated['relative_path'], 'new/clip.mp4')
                self.assertEqual(updated['tags'], ['重点'])
                self.assertEqual(updated['notes'], '核心笔记')
                self.assertEqual(updated['favorite'], 3)
            finally:
                store.close()

    def test_store_wal_and_duplicates_same_res_and_tie_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            store = Store(base / 'library.sqlite3')
            root = tk.Tk()
            root.withdraw()
            try:
                mode = store.db.execute('PRAGMA journal_mode').fetchone()[0]
                self.assertEqual(mode.lower(), 'wal')
                sid = store.add_source('Disk', str(base / 'disk'))
                store.apply_scan(sid, [
                    ScanEntry('dup/a.mp4', 5000, 1.0, 60.0, 1920, 1080),
                    ScanEntry('dup/a - copy.mp4', 5000, 1.0, 60.0, 1920, 1080),
                    ScanEntry('dup/no_meta.mp4', 1000, 1.0),
                ])
                self.assertEqual(len(candidates(store.db, 'seconds', sid, 'dup', same_resolution=False)), 0)
                same = candidates(store.db, 'seconds', sid, 'dup', same_resolution=True)
                self.assertEqual(len(same), 1)
                self.assertEqual(len(same[0][1]), 2)
                self.assertEqual(store.missing_media_info_count(sid, 'dup'), 1)

                app = Application(root, store)
                app.navigate(f'folder:{sid}:dup')
                win = DuplicateWindow(app)
                win.select_lower()
                # Tie on both resolution and size: keeps exactly 1, selects the other 1!
                self.assertEqual(len(win.table.selection()), 1)
                win.destroy()
            finally:
                root.destroy()
                store.close()

    def test_gallery_cjk_fit_and_heart_double_click_and_prefs(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            store = Store(base / 'library.sqlite3')
            sid = store.add_source('Disk', str(base / 'disk'))
            store.apply_scan(sid, [ScanEntry('中文超长标题测试课程第一讲深入浅出数据结构与算法实战完整版高清.mp4', 100, 1.0)])
            vid = str(store.videos()[0]['id'])
            root = tk.Tk()
            root.withdraw()
            try:
                app = Application(root, store)
                root.update()
                fitted = Gallery.fit_lines('中文超长标题测试课程第一讲深入浅出数据结构与算法实战完整版高清.mp4',
                                           app.gallery.title_font, 220, max_lines=2)
                lines = fitted.split('\n')
                self.assertLessEqual(len(lines), 2)
                for line in lines:
                    self.assertLessEqual(app.gallery.title_font.measure(line), 224)

                # Verify double click on heart does not add a second like
                with patch.object(app.gallery, 'hit', return_value=('heart', vid)):
                    app.gallery.click_card(SimpleNamespace(x=0, y=0, state=0))
                    app.gallery.open_card(SimpleNamespace(x=0, y=0, state=0))
                self.assertEqual(store.is_favorite(int(vid)), 1)

                # Verify prefs save & restore
                app.toggle_view()
                app.toggle_details()
                app.close()
            finally:
                store.close()

            store2 = Store(base / 'library.sqlite3')
            root2 = tk.Tk()
            root2.withdraw()
            try:
                app2 = Application(root2, store2)
                self.assertFalse(app2.gallery_mode)
                self.assertTrue(app2.details_visible)
            finally:
                root2.destroy()
                store2.close()

    def test_recycle_case_insensitive_path_matching(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            media = base / 'Media'
            media.mkdir()
            clip = media / 'v.mp4'
            clip.write_bytes(b'abc')
            st = clip.stat()
            store = Store(base / 'library.sqlite3')
            try:
                raw = str(media)
                lower = raw[0].lower() + raw[1:]
                sid = store.add_source('M', lower)
                store.apply_scan(sid, [ScanEntry('v.mp4', st.st_size, st.st_mtime)])
                vid = store.videos()[0]['id']
                from xueji.duplicates import Candidate
                cand = Candidate(Path(raw) / 'v.mp4', st.st_size, 0, 0, 0, vid, st.st_mtime)
                remove_candidate(store, cand, recycle=False)
                self.assertEqual(store.videos(), [])
            finally:
                store.close()

    def test_player_fullscreen_hides_dock_and_playlist_like_updates_current_only(self):
        import subprocess
        import time
        from xueji.thumbnails import find_ffmpeg
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            src = base / 'media'
            src.mkdir()
            c1 = src / '01.mp4'
            c2 = src / '02.mp4'
            subprocess.run([str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                            '-i', 'testsrc=size=320x180:rate=10', '-t', '3', '-c:v', 'mpeg4', str(c1)],
                           check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            c2.write_bytes(c1.read_bytes())
            store = Store(base / 'library.sqlite3')
            sid = store.add_source('M', str(src))
            store.apply_scan(sid, scan(src))
            vids = [v['id'] for v in store.videos()]
            root = tk.Tk()
            root.withdraw()
            try:
                app = Application(root, store)
                app.video_tree.selection_set(str(vids[0]))
                app.on_video_selection()
                app.open_video()
                player = app.player
                self.assertIsNone(player.before_like_video)
                deadline = time.monotonic() + 10
                while not player.ready and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.03)
                self.assertTrue(player.ready)
                # Like the OTHER video in playlist; current video's like button must stay unliked
                player.toggle_like(True, video_id=vids[1])
                self.assertEqual(store.is_favorite(vids[1]), 1)
                self.assertEqual(store.is_favorite(vids[0]), 0)
                self.assertIn('♡', player.like_button.cget('text'))

                # Fullscreen hides bottom dock and exits cleanly
                player.toggle_fullscreen()
                self.assertTrue(player.full)
                self.assertEqual(player.dock.winfo_manager(), '')
                player.toggle_fullscreen()
                self.assertFalse(player.full)
                self.assertEqual(player.dock.winfo_manager(), 'pack')

                # Persist speed & volume across restart
                player.speed.set('1.5')
                player.on_speed_selected()
                player.volume.set(45)
                player.on_volume_change(45)
                app.close_player()
                self.assertEqual(app.prefs['player_speed'], '1.5')
                self.assertEqual(app.prefs['player_volume'], 45.0)
            finally:
                app.close_player()
                root.destroy()
                store.close()


if __name__ == '__main__':
    unittest.main()
