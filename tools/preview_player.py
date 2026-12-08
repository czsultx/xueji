"""Preview the player using disposable generated media only."""
import argparse
import ctypes
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tkinter as tk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.preview import capture
from xueji.app import Application
from xueji.scanner import scan
from xueji.store import Store
from xueji.thumbnails import find_ffmpeg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--markers', action='store_true')
    args = parser.parse_args()
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (OSError, AttributeError):
        pass

    with tempfile.TemporaryDirectory(prefix='xueji-player-preview-') as temp:
        base = Path(temp)
        source = base / '模拟课程'
        source.mkdir()
        clip = source / '01 播放器功能演示.mp4'
        subprocess.run(
            [str(find_ffmpeg()), '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=960x540:rate=15',
             '-t', '12', '-c:v', 'mpeg4', str(clip)],
            check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        store = Store(base / 'catalog.sqlite3')
        root = None
        app = None
        try:
            sid = store.add_source('示例学习硬盘', str(source))
            store.apply_scan(sid, scan(source))
            vid = store.videos()[0]['id']
            root = tk.Tk()
            root.withdraw()
            app = Application(root, store)
            app.video_tree.selection_set(str(vid))
            app.on_video_selection()
            app.open_video()
            if app.player is None:
                raise RuntimeError('Player window failed to open')
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                root.update()
                if app.player.ready and app.player.position > 1:
                    break
                time.sleep(.03)
            if not app.player.ready:
                raise RuntimeError('Preview media did not load')
            app.player.send('set', 'pause', 'yes')
            if args.markers:
                store.save_markers(vid, [{'time': 1.2, 'title': '开场重点'}, {'time': 5, 'title': '练习与回顾'}])
                app.player.markers_panel.refresh()
                app.player.markers_panel.master.select(app.player.markers_panel)
            root.update()
            output = Path('docs/preview-markers.png' if args.markers else 'docs/preview-player.png').absolute()
            output.parent.mkdir(parents=True, exist_ok=True)
            capture(app.player, output)
            print(output)
        finally:
            if app is not None:
                app.close_player()
            store.close()
            if root is not None:
                root.destroy()


if __name__ == '__main__':
    main()
