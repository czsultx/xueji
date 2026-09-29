import hashlib
from pathlib import Path
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from xueji.thumbnails import find_ffmpeg
from xueji.mpv_engine import MPV


class MPVTests(unittest.TestCase):
    def test_real_clip_pause_seek_speed_and_readonly(self):
        with tempfile.TemporaryDirectory() as temp:
            clip=Path(temp)/'中文 视频.mp4'
            subprocess.run([str(find_ffmpeg()),'-v','error','-f','lavfi','-i','testsrc=size=320x180:rate=15',
                            '-t','8','-c:v','mpeg4',str(clip)],check=True,capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            original=(hashlib.sha256(clip.read_bytes()).digest(),clip.stat().st_mtime_ns)
            root=tk.Tk()
            root.attributes('-alpha',0)
            surface=tk.Frame(root,width=320,height=180,bg='black')
            surface.pack()
            root.update()
            player=None
            try:
                player=MPV(surface.winfo_id(),mute=True)
                def wait(predicate):
                    deadline=time.monotonic()+12
                    while time.monotonic()<deadline:
                        root.update()
                        events=player.poll()
                        self.assertFalse([e for e in events if e[0]=='error'],events)
                        if predicate():
                            return
                        time.sleep(.03)
                    self.fail(f'Timed out: {player.values}')
                player.load(clip,1)
                wait(lambda:player.values.get('duration',0)>7 and player.values.get('time-pos',0)>=1)
                player.command('set','pause','yes')
                wait(lambda:player.values.get('pause')==1)
                player.command('seek','3','absolute+exact')
                wait(lambda:abs(player.values.get('time-pos',0)-3)<.2)
                player.command('set','speed','1.5')
                wait(lambda:player.values.get('speed')==1.5)
                self.assertEqual(original,(hashlib.sha256(clip.read_bytes()).digest(),clip.stat().st_mtime_ns))
                self.assertEqual([p.name for p in Path(temp).iterdir()],[clip.name])
            finally:
                if player:
                    thread=player.close()
                    if thread:
                        thread.join(5)
                root.destroy()
