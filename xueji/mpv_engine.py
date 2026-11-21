"""Small libmpv bridge: async commands and nonblocking event polling."""
import ctypes as c
from pathlib import Path
import sys
import threading


class Event(c.Structure):
    _fields_ = [('id',c.c_int),('error',c.c_int),('userdata',c.c_uint64),('data',c.c_void_p)]


class Property(c.Structure):
    _fields_ = [('name',c.c_char_p),('format',c.c_int),('data',c.c_void_p)]


def library_path():
    if getattr(sys,'frozen',False):
        replacement = Path(sys.executable).parent/'libmpv-2.dll'
        if replacement.is_file():
            return replacement
    base = Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[1]))
    path = base/'bin'/'libmpv-2.dll' if getattr(sys,'frozen',False) else base/'.build'/'libmpv'/'libmpv-2.dll'
    if not path.is_file():
        raise FileNotFoundError('缺少播放组件，请使用完整版学迹，或通过“更多”使用外部播放器。')
    return path


class MPV:
    def __init__(self, window_id, *, mute=False):
        self.lib = c.CDLL(str(library_path()))
        signatures = {
            'mpv_create': ([],c.c_void_p),
            'mpv_initialize': ([c.c_void_p],c.c_int),
            'mpv_set_option_string': ([c.c_void_p,c.c_char_p,c.c_char_p],c.c_int),
            'mpv_command': ([c.c_void_p,c.POINTER(c.c_char_p)],c.c_int),
            'mpv_command_async': ([c.c_void_p,c.c_uint64,c.POINTER(c.c_char_p)],c.c_int),
            'mpv_observe_property': ([c.c_void_p,c.c_uint64,c.c_char_p,c.c_int],c.c_int),
            'mpv_wait_event': ([c.c_void_p,c.c_double],c.POINTER(Event)),
            'mpv_terminate_destroy': ([c.c_void_p],None),
            'mpv_error_string': ([c.c_int],c.c_char_p),
        }
        for name,(args,result) in signatures.items():
            fn=getattr(self.lib,name)
            fn.argtypes,fn.restype=args,result
        self.handle=self.lib.mpv_create()
        if not self.handle:
            raise RuntimeError('无法创建播放内核。')
        self.values={}
        self.sequence=0
        self.pending={}
        self.closed=None
        try:
            options={'wid':str(window_id),'config':'no','load-scripts':'no','ytdl':'no',
                     'input-default-bindings':'no','input-vo-keyboard':'no','osc':'no',
                     'save-position-on-quit':'no','resume-playback':'no','sub-auto':'no',
                     'audio-file-auto':'no','keep-open':'yes','idle':'yes','hwdec':'auto-safe',
                     'demuxer-lavf-o':'protocol_whitelist=[file,pipe,crypto,data]',
                     'volume':'70','mute':'yes' if mute else 'no'}
            for key,value in options.items():
                self.check(self.lib.mpv_set_option_string(self.handle,key.encode(),value.encode()))
            self.check(self.lib.mpv_initialize(self.handle))
            for name,fmt in [('time-pos',5),('duration',5),('pause',3),('eof-reached',3),('speed',5),('volume',5)]:
                self.check(self.lib.mpv_observe_property(self.handle,0,name.encode(),fmt))
        except Exception:
            self.lib.mpv_terminate_destroy(self.handle)
            self.handle=None
            raise

    def check(self, code):
        if code < 0:
            raise RuntimeError(self.lib.mpv_error_string(code).decode('utf-8','replace'))

    def command(self,*args):
        if not self.handle:
            return
        argv=(c.c_char_p*(len(args)+1))(*[str(arg).encode('utf-8') for arg in args],None)
        self.sequence+=1
        self.check(self.lib.mpv_command_async(self.handle,self.sequence,argv))
        self.pending[self.sequence]=args[0]

    def screenshot(self,path):
        args=(c.c_char_p*4)(b'screenshot-to-file',str(path).encode('utf-8'),b'video',None)
        self.check(self.lib.mpv_command(self.handle,args))

    def load(self,path,start=0):
        self.values.clear()
        self.command('loadfile',str(path),'replace','-1',f'start={max(0,start):.3f}')

    def poll(self):
        events=[]
        if not self.handle:
            return events
        for _ in range(100):
            event=self.lib.mpv_wait_event(self.handle,0).contents
            if event.id == 0:
                break
            if event.id == 22 and event.data:
                prop=c.cast(event.data,c.POINTER(Property)).contents
                if prop.data and prop.format in (3,5):
                    value=c.cast(prop.data,c.POINTER(c.c_int if prop.format == 3 else c.c_double)).contents.value
                    self.values[prop.name.decode()]=value
            elif event.id == 8:
                events.append(('loaded',None))
            elif event.id == 7 and event.data:
                info=c.cast(event.data,c.POINTER(c.c_int))
                if info[0] == 4:
                    events.append(('error',self.lib.mpv_error_string(info[1]).decode('utf-8','replace')))
            elif event.id == 5:
                command=self.pending.pop(event.userdata,None)
                if event.error < 0:
                    events.append(('error' if command=='loadfile' else 'warning',
                                   self.lib.mpv_error_string(event.error).decode('utf-8','replace')))
        return events

    def close(self):
        if self.handle:
            handle,self.handle=self.handle,None
            self.closed=threading.Thread(target=self.lib.mpv_terminate_destroy,args=(handle,),daemon=True)
            self.closed.start()
        return self.closed
