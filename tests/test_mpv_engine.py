import ctypes as c
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch
from xueji.thumbnails import find_ffmpeg
from xueji import mpv_engine
from xueji.mpv_engine import MPV


class _FakeMpvLib:
    """In-memory ctypes-compatible stub for testing MPV event state machine without loading DLL."""
    def __init__(self):
        self.queue = []
        self._keepalive = []
        self.commands = []
        self.props = {}
        self.freed = []
        self.destroyed = []
        self._allocs = {}

    def push_event(self, ev_id, *, error=0, userdata=0, data=None):
        ev = mpv_engine.Event(ev_id, error, userdata, data or 0)
        self._keepalive.append(ev)
        self.queue.append(ev)

    def push_prop_double(self, name, val):
        v = c.c_double(val)
        p = mpv_engine.Property(name.encode(), mpv_engine.MPV_FORMAT_DOUBLE, c.addressof(v))
        self._keepalive.extend([v, p])
        self.push_event(mpv_engine.MPV_EVENT_PROPERTY_CHANGE, data=c.addressof(p))

    def push_prop_none(self, name):
        p = mpv_engine.Property(name.encode(), mpv_engine.MPV_FORMAT_NONE, 0)
        self._keepalive.append(p)
        self.push_event(mpv_engine.MPV_EVENT_PROPERTY_CHANGE, data=c.addressof(p))

    def push_end_file(self, reason, error=0):
        ef = mpv_engine.EndFile(reason, error)
        self._keepalive.append(ef)
        self.push_event(mpv_engine.MPV_EVENT_END_FILE, data=c.addressof(ef))

    def mpv_create(self):
        return 0x1234

    def mpv_initialize(self, _h):
        return 0

    def mpv_set_option_string(self, _h, _k, _v):
        return 0

    def mpv_observe_property(self, _h, _u, _n, _f):
        return 0

    def mpv_command(self, _h, _argv):
        return 0

    def mpv_command_node(self, _h, node_ptr, _result):
        node = node_ptr._obj if hasattr(node_ptr, '_obj') else node_ptr.contents
        nlist = node.u.list.contents
        entry = {}
        for i in range(nlist.num):
            k = nlist.keys[i].decode('utf-8')
            v = nlist.values[i]
            if v.format == mpv_engine.MPV_FORMAT_STRING:
                entry[k] = v.u.string.decode('utf-8')
            elif v.format == mpv_engine.MPV_FORMAT_INT64:
                entry[k] = v.u.int64
            elif v.format == mpv_engine.MPV_FORMAT_FLAG:
                entry[k] = bool(v.u.flag)
            elif v.format == mpv_engine.MPV_FORMAT_DOUBLE:
                entry[k] = v.u.double_
        self.commands.append(('node', entry))
        return 0

    def mpv_command_async(self, _h, req_id, argv):
        parts = []
        i = 0
        while argv[i] is not None:
            parts.append(argv[i].decode('utf-8'))
            i += 1
        self.commands.append((req_id, parts))
        return 0

    def mpv_wait_event(self, _h, _timeout):
        if self.queue:
            ev = self.queue.pop(0)
        else:
            ev = mpv_engine.Event(mpv_engine.MPV_EVENT_NONE, 0, 0, 0)
            self._keepalive.append(ev)
        return c.pointer(ev)

    def mpv_get_property_string(self, _h, name):
        val = self.props.get(name.decode('utf-8'))
        if val is None:
            return None
        buf = c.create_string_buffer(val.encode('utf-8'))
        ptr = c.addressof(buf)
        self._allocs[ptr] = buf
        return ptr

    def mpv_free(self, ptr):
        self.freed.append(ptr)
        self._allocs.pop(ptr, None)

    def mpv_terminate_destroy(self, h):
        self.destroyed.append(h)

    def mpv_error_string(self, code):
        return f'err({code})'.encode('utf-8')


class MPVStateMachineTests(unittest.TestCase):
    def _make_mpv(self):
        fake = _FakeMpvLib()
        with patch('xueji.mpv_engine._load_library', return_value=fake), \
             patch('xueji.mpv_engine.library_path', return_value=Path('fake.dll')):
            m = MPV(1, mute=True)
        return m, fake

    def test_loads_pending_filters_stale_events_and_mpv_format_none_clears_key(self):
        m, fake = self._make_mpv()
        m.load('first.mp4', 0)
        # Stale events before START_FILE must be ignored while _loads_pending > 0
        fake.push_prop_double('time-pos', 99.0)
        fake.push_event(mpv_engine.MPV_EVENT_FILE_LOADED)
        fake.push_end_file(mpv_engine.MPV_END_FILE_REASON_ERROR, -10)
        self.assertEqual(m.poll(), [])
        self.assertNotIn('time-pos', m.values)

        # START_FILE drops _loads_pending to 0; subsequent events take effect
        fake.push_event(mpv_engine.MPV_EVENT_START_FILE)
        fake.push_prop_double('time-pos', 12.5)
        fake.push_event(mpv_engine.MPV_EVENT_FILE_LOADED)
        events = m.poll()
        self.assertEqual(events, [('loaded', None)])
        self.assertAlmostEqual(m.values['time-pos'], 12.5)

        # MPV_FORMAT_NONE removes the property key
        fake.push_prop_none('time-pos')
        m.poll()
        self.assertNotIn('time-pos', m.values)

        # END_FILE with ERROR emits ('error', ...)
        fake.push_end_file(mpv_engine.MPV_END_FILE_REASON_ERROR, -13)
        self.assertEqual(m.poll(), [('error', 'err(-13)')])

    def test_command_reply_error_vs_warning_track_list_and_idempotent_close(self):
        m, fake = self._make_mpv()
        m.load('broken.mp4', 0)
        load_seq = m._active_load_seq
        fake.push_event(mpv_engine.MPV_EVENT_COMMAND_REPLY, error=-7, userdata=load_seq)
        self.assertEqual(m.poll(), [('error', 'err(-7)')])
        self.assertEqual(m._loads_pending, 0)

        sub_seq = m.command('sub-add', 'missing.srt')
        fake.push_event(mpv_engine.MPV_EVENT_COMMAND_REPLY, error=-5, userdata=sub_seq)
        self.assertEqual(m.poll(), [('warning', 'err(-5)')])

        # track_list parses JSON and frees native string
        fake.props['track-list'] = json.dumps([
            {'id': 1, 'type': 'audio', 'lang': 'jpn', 'selected': True},
            {'id': 2, 'type': 'sub', 'title': '中文字幕', 'selected': False},
        ])
        tracks = m.track_list()
        self.assertEqual(len(tracks), 2)
        self.assertEqual(tracks[1]['title'], '中文字幕')
        self.assertEqual(len(fake.freed), 1)

        # Test osd-overlay node command (set + remove)
        m.set_osd_overlay(1, r'{\an2}你好世界\NHello')
        m.remove_osd_overlay(1)
        node_cmds = [x[1] for x in fake.commands if x[0] == 'node']
        self.assertEqual(len(node_cmds), 2)
        self.assertEqual(node_cmds[0]['name'], 'osd-overlay')
        self.assertEqual(node_cmds[0]['format'], 'ass-events')
        self.assertIn('你好世界', node_cmds[0]['data'])
        self.assertEqual(node_cmds[1]['format'], 'none')

        # Idempotent close() calls mpv_terminate_destroy exactly once
        t1 = m.close()
        t1.join(2)
        t2 = m.close()
        self.assertIs(t1, t2)
        self.assertEqual(fake.destroyed, [0x1234])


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
                # Real libmpv C ABI verification for ASS osd-overlay
                player.set_osd_overlay(1, r'{\an2\pos(640,670)\fs28}实时双语字幕测试\NLive subtitle test')
                player.remove_osd_overlay(1)
                self.assertEqual(original,(hashlib.sha256(clip.read_bytes()).digest(),clip.stat().st_mtime_ns))
                self.assertEqual([p.name for p in Path(temp).iterdir()],[clip.name])
            finally:
                if player:
                    thread=player.close()
                    if thread:
                        thread.join(5)
                root.destroy()
