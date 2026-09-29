"""Preview the player using disposable generated media only."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tkinter as tk
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from preview import capture
from xueji.app import Application
from xueji.scanner import scan
from xueji.store import Store
from xueji.thumbnails import find_ffmpeg

with tempfile.TemporaryDirectory(prefix='xueji-player-preview-') as temp:
    base=Path(temp)
    source=base/'模拟课程'
    source.mkdir()
    clip=source/'01 播放器功能演示.mp4'
    subprocess.run([str(find_ffmpeg()),'-v','error','-f','lavfi','-i','testsrc2=size=960x540:rate=15',
                    '-t','12','-c:v','mpeg4',str(clip)],check=True,capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    store=Store(base/'catalog.sqlite3')
    sid=store.add_source('示例学习硬盘',str(source))
    store.apply_scan(sid,scan(source))
    vid=store.videos()[0]['id']
    root=tk.Tk()
    root.withdraw()
    app=Application(root,store)
    try:
        app.video_tree.selection_set(str(vid))
        app.on_video_selection()
        app.open_video()
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            root.update()
            if app.player.ready and app.player.position>1:
                break
            time.sleep(.03)
        if not app.player.ready:
            raise RuntimeError('Preview media did not load')
        app.player.send('set','pause','yes')
        if '--markers' in sys.argv:
            store.save_markers(vid,[{'time':1.2,'title':'开场重点'}, {'time':5,'title':'练习与回顾'}])
            app.player.markers_panel.refresh()
            app.player.markers_panel.master.select(app.player.markers_panel)
        root.update()
        output = 'docs/preview-markers.png' if '--markers' in sys.argv else 'docs/preview-player.png'
        capture(app.player,Path(output).absolute())
        print(output)
    finally:
        app.close_player()
        store.close()
        root.destroy()
