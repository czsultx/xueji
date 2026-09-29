"""Isolated smoke workflow, also runnable from the packaged executable."""
from pathlib import Path
import tempfile
import tkinter as tk
import time
import subprocess
import hashlib
from unittest.mock import patch

from .app import Application
from .scanner import scan
from .store import Store
from .thumbnails import find_ffmpeg


def run_smoke():
    checks = 0
    with tempfile.TemporaryDirectory(prefix='xueji-smoke-') as temp:
        base = Path(temp)
        source = base / '资料盘'
        (source / 'Python').mkdir(parents=True)
        clip = source / 'Python' / '01 入门.mp4'
        subprocess.run([str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                        '-i', 'testsrc=size=320x180:rate=10', '-t', '1', '-c:v', 'mpeg4', str(clip)],
                       check=True, capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        original = (hashlib.sha256(clip.read_bytes()).digest(), clip.stat().st_mtime_ns)
        (source / 'Python' / '02 项目.mkv').write_bytes(b'test video')
        root = tk.Tk()
        root.withdraw()
        store = Store(base / 'catalog.sqlite3')
        errors = []
        root.report_callback_exception = lambda *args: errors.append(str(args[1]))
        try:
            app = Application(root, store)

            def wait_scan():
                deadline = time.monotonic() + 10
                while app.scan_active and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                assert not app.scan_active, 'Scan did not finish'

            root.update()
            assert not app.video_tree.get_children()
            checks += 1
            sid = store.add_source('学习硬盘', str(source))
            app.scan_source(sid)
            wait_scan()
            app.refresh_all()
            root.update()
            assert len(app.video_tree.get_children()) == 2
            checks += 1
            app.scan_source(sid)
            app.cancel_scan()
            wait_scan()
            assert len(store.videos()) == 2
            assert '取消' in app.status_var.get()
            checks += 1
            first = app.video_tree.get_children()[0]
            app.video_tree.selection_set(first)
            app.on_video_selection()
            assert store.thumbnail(int(first)) is not None
            assert app.detail_photo is not None
            assert original == (hashlib.sha256(clip.read_bytes()).digest(), clip.stat().st_mtime_ns)
            checks += 1
            app.tags_var.set('Python，入门')
            app.notes.insert('1.0', '理解变量和基本类型')
            app.state_var.set('在学')
            app.save_details()
            assert store.video(int(first))['notes'] == '理解变量和基本类型'
            checks += 1
            with patch('xueji.actions.NotesDialog') as dialog:
                dialog.return_value.result = '理解变量和基本类型\n03:20 复习，练习'
                app.notes_button.invoke()
                assert store.video(int(first))['notes'] == dialog.return_value.result
                assert store.video(int(first))['tags'] == ['Python', '入门']
                dialog.return_value.result = None
                app.edit_notes()
                assert store.video(int(first))['notes'].endswith('03:20 复习，练习')
            checks += 1
            app.favorite_button.invoke()
            assert store.video(int(first))['favorite']
            app.navigate('favorites')
            assert app.video_tree.get_children() == (first,)
            app.favorite_button.invoke()
            assert not app.video_tree.get_children()
            app.navigate('all')
            app.video_tree.selection_set(first)
            app.on_video_selection()
            with patch('xueji.actions.TagDialog') as dialog:
                dialog.return_value.result = ['Python', '手动新增']
                app.choose_tags()
                assert store.video(int(first))['tags'] == ['Python', '手动新增']
                dialog.return_value.result = None
                app.choose_tags()
                assert store.video(int(first))['tags'] == ['Python', '手动新增']
            checks += 2
            topic = store.add_collection('Python 学习路线')
            store.add_to_collection(topic, [int(first)])
            app.refresh_all()
            app.navigate(f'collection:{topic}')
            assert len(app.video_tree.get_children()) == 1
            checks += 1
            app.navigate('tag:Python')
            assert len(app.video_tree.get_children()) == 1
            checks += 1
            source.rename(base / '硬盘已断开')
            with patch('xueji.actions.messagebox.showwarning') as warning:
                app.scan_source(sid)
                wait_scan()
                assert warning.call_count == 1
                assert all(not video['missing'] for video in store.videos())
                checks += 1
            # Prove startup, browsing, edits and filters never probe the source disk.
            with patch('os.scandir', side_effect=AssertionError('Unexpected disk scan')), patch('pathlib.Path.is_file', side_effect=AssertionError('Unexpected file probe')), patch('pathlib.Path.is_dir', side_effect=AssertionError('Unexpected directory probe')):
                app.navigate('all')
                app.search_var.set('变量')
                app.run_search()
                assert len(app.video_tree.get_children()) == 1
                checks += 1
                app.video_tree.selection_set(first)
                app.on_video_selection()
                app.notes.insert('end', '\n硬盘离线时继续整理')
                app.flush_editor()
                assert '离线' in store.video(int(first))['notes']
                checks += 1
            app.search_var.set('')
            app.run_search()
            app.navigate(f'source:{sid}')
            assert app.video_tree.get_children() == (f'folder:{sid}:Python',)
            app.video_tree.selection_set(f'folder:{sid}:Python')
            app.on_video_selection()
            assert app.selected_ids() == []
            app.activate_selection()
            assert len(app.video_tree.get_children()) == 2
            app.go_parent()
            assert len(app.video_tree.get_children()) == 1
            checks += 2
            app.navigate(f'folder:{sid}:Python')
            assert len(app.video_tree.get_children()) == 2
            checks += 1
            backup = base / 'test.xueji'
            store.backup(backup)
            store.restore(backup)
            app.refresh_all()
            assert app.stat_vars['total'].get() == '2'
            checks += 1
            root.update()
            assert not errors, errors
            checks += 1
        finally:
            store.close()
            root.destroy()
    return {'ok': True, 'checks': checks, 'message': 'Desktop workflow passed with isolated temporary data.'}
