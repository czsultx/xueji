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
                        '-i', 'testsrc=size=320x180:rate=10', '-t', '8', '-c:v', 'mpeg4', str(clip)],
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
            from types import SimpleNamespace
            app.gallery.choose(first, SimpleNamespace(state=0))
            assert app.selected_ids() == [int(first)]
            app.toggle_details()
            assert app.details_visible
            app.toggle_details()
            app.toggle_view()
            assert not app.gallery_mode
            app.toggle_view()
            checks += 1
            app.video_tree.selection_set(first)
            app.on_video_selection()
            assert store.thumbnail(int(first)) is not None
            assert app.detail_photo is not None
            assert original == (hashlib.sha256(clip.read_bytes()).digest(), clip.stat().st_mtime_ns)
            checks += 1
            def wait_play(predicate):
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    root.update()
                    if predicate():
                        return
                    time.sleep(.03)
                raise AssertionError('Player did not reach expected state')
            app.open_video()
            wait_play(lambda: app.player.ready and app.player.duration >= 7)
            app.player.send('set', 'pause', 'yes')
            app.player.send('seek', 3, 'absolute+exact')
            wait_play(lambda: abs(app.player.position - 3) < .2)
            app.player.markers_panel.title_var.set('重点片段')
            app.player.markers_panel.add()
            marker_path = store.marker_config_path(int(first))
            assert marker_path.is_file()
            app.player.send('seek', 1, 'absolute+exact')
            wait_play(lambda: abs(app.player.position - 1) < .2)
            panel = app.player.markers_panel
            panel.listing.selection_set('0')
            panel.jump()
            wait_play(lambda: app.player.position >= 3)
            app.player.send('set', 'pause', 'yes')
            app.player.send('seek', 3, 'absolute+exact')
            wait_play(lambda: abs(app.player.position - 3) < .2)
            checks += 1
            app.player.send('sub-add', str(base / 'absent.srt'), 'select')
            wait_play(lambda: app.player.status.get().startswith('操作未完成'))
            assert app.player.ready
            app.player.toggle_fullscreen()
            assert app.player.full
            app.player.toggle_fullscreen()
            app.close_player()
            assert abs(store.playback(int(first))['position'] - 3) < .2
            app.open_video()
            wait_play(lambda: app.player.ready and app.player.position >= 3)
            assert app.player.markers_panel.rows[0]['title'] == '重点片段'
            panel = app.player.markers_panel
            panel.listing.selection_set('0')
            panel.title_var.set('新的片段名')
            panel.rename()
            assert store.markers(int(first))[0]['title'] == '新的片段名'
            panel.listing.selection_set('0')
            panel.remove()
            assert store.markers(int(first)) == []
            assert sorted(p.name for p in clip.parent.iterdir()) == ['01 入门.mp4','02 项目.mkv']
            checks += 1
            with patch('xueji.player.NotesDialog') as dialog:
                dialog.return_value.result = '播放窗口备注'
                app.player.edit_note()
                assert store.video(int(first))['notes'] == '播放窗口备注'
                dialog.return_value.result = ''
                app.player.edit_note()
            app.close_player()
            assert original == (hashlib.sha256(clip.read_bytes()).digest(), clip.stat().st_mtime_ns)
            checks += 3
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
            assert not app.rows
            app.navigate(f'favsource:{sid}')
            app.navigate(f'favfolder:{sid}:Python')
            assert app.video_tree.get_children() == (first,)
            app.video_tree.selection_set(first)
            app.on_video_selection()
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
            if 'app' in locals():
                app.close_player()
            store.close()
            root.destroy()
    return {'ok': True, 'checks': checks, 'message': 'Desktop workflow passed with isolated temporary data.'}
