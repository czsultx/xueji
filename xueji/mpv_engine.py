"""Small libmpv bridge: async commands and nonblocking event polling."""
import ctypes as c
import json
import math
from pathlib import Path
import sys
import threading

MPV_FORMAT_NONE = 0
MPV_FORMAT_STRING = 1
MPV_FORMAT_FLAG = 3
MPV_FORMAT_INT64 = 4
MPV_FORMAT_DOUBLE = 5
MPV_FORMAT_NODE = 6
MPV_FORMAT_NODE_ARRAY = 7
MPV_FORMAT_NODE_MAP = 8

MPV_EVENT_NONE = 0
MPV_EVENT_COMMAND_REPLY = 5
MPV_EVENT_START_FILE = 6
MPV_EVENT_END_FILE = 7
MPV_EVENT_FILE_LOADED = 8
MPV_EVENT_PROPERTY_CHANGE = 22

MPV_END_FILE_REASON_ERROR = 4

_LIB_CACHE = {}
_LIB_LOCK = threading.Lock()


class Event(c.Structure):
    _fields_ = [('id', c.c_int), ('error', c.c_int), ('userdata', c.c_uint64), ('data', c.c_void_p)]


class Property(c.Structure):
    _fields_ = [('name', c.c_char_p), ('format', c.c_int), ('data', c.c_void_p)]


class EndFile(c.Structure):
    _fields_ = [('reason', c.c_int), ('error', c.c_int)]


class NodeList(c.Structure):
    pass


class NodeUnion(c.Union):
    _fields_ = [
        ('string', c.c_char_p),
        ('flag', c.c_int),
        ('int64', c.c_int64),
        ('double_', c.c_double),
        ('list', c.POINTER(NodeList)),
        ('ba', c.c_void_p),
    ]


class Node(c.Structure):
    _fields_ = [('u', NodeUnion), ('format', c.c_int)]


NodeList._fields_ = [
    ('num', c.c_int),
    ('values', c.POINTER(Node)),
    ('keys', c.POINTER(c.c_char_p)),
]


def library_path():
    if getattr(sys, 'frozen', False):
        bundled = Path(sys._MEIPASS) / 'bin' / 'libmpv-2.dll'
        if bundled.is_file():
            return bundled
        replacement = Path(sys.executable).parent / 'libmpv-2.dll'
        if replacement.is_file():
            return replacement
        raise FileNotFoundError('缺少播放组件，请使用完整版学迹，或通过“更多”使用外部播放器。')
    base = Path(__file__).resolve().parents[1]
    path = base / '.build' / 'libmpv' / 'libmpv-2.dll'
    if not path.is_file():
        raise FileNotFoundError('缺少播放组件，请使用完整版学迹，或通过“更多”使用外部播放器。')
    return path


def _load_library(path):
    key = str(path)
    with _LIB_LOCK:
        lib = _LIB_CACHE.get(key)
        if lib is not None:
            return lib
        lib = c.CDLL(key)
        signatures = {
            'mpv_create': ([], c.c_void_p),
            'mpv_initialize': ([c.c_void_p], c.c_int),
            'mpv_set_option_string': ([c.c_void_p, c.c_char_p, c.c_char_p], c.c_int),
            'mpv_command': ([c.c_void_p, c.POINTER(c.c_char_p)], c.c_int),
            'mpv_command_async': ([c.c_void_p, c.c_uint64, c.POINTER(c.c_char_p)], c.c_int),
            'mpv_command_node': ([c.c_void_p, c.POINTER(Node), c.c_void_p], c.c_int),
            'mpv_observe_property': ([c.c_void_p, c.c_uint64, c.c_char_p, c.c_int], c.c_int),
            'mpv_wait_event': ([c.c_void_p, c.c_double], c.POINTER(Event)),
            'mpv_get_property_string': ([c.c_void_p, c.c_char_p], c.c_void_p),
            'mpv_free': ([c.c_void_p], None),
            'mpv_terminate_destroy': ([c.c_void_p], None),
            'mpv_error_string': ([c.c_int], c.c_char_p),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(lib, name)
            fn.argtypes, fn.restype = args, result
        _LIB_CACHE[key] = lib
        return lib


class MPV:
    def __init__(self, window_id, *, mute=False):
        self.lib = _load_library(library_path())
        self.handle = self.lib.mpv_create()
        if not self.handle:
            raise RuntimeError('无法创建播放内核。')
        self.values = {}
        self.sequence = 0
        self.pending = {}
        self.closed = None
        self._loads_pending = 0
        self._active_load_seq = 0
        try:
            options = {'wid': str(window_id), 'config': 'no', 'load-scripts': 'no', 'ytdl': 'no',
                       'input-default-bindings': 'no', 'input-vo-keyboard': 'no', 'osc': 'no',
                       'save-position-on-quit': 'no', 'resume-playback': 'no', 'sub-auto': 'no',
                       'audio-file-auto': 'no', 'keep-open': 'yes', 'idle': 'yes', 'hwdec': 'auto-safe',
                       'demuxer-lavf-o': 'protocol_whitelist=[file,pipe,crypto,data]',
                       'volume': '70', 'mute': 'yes' if mute else 'no'}
            for key, value in options.items():
                self.check(self.lib.mpv_set_option_string(self.handle, key.encode(), value.encode()))
            self.check(self.lib.mpv_initialize(self.handle))
            observed = [
                ('time-pos', MPV_FORMAT_DOUBLE), ('duration', MPV_FORMAT_DOUBLE),
                ('pause', MPV_FORMAT_FLAG), ('eof-reached', MPV_FORMAT_FLAG),
                ('speed', MPV_FORMAT_DOUBLE), ('volume', MPV_FORMAT_DOUBLE),
            ]
            for name, fmt in observed:
                self.check(self.lib.mpv_observe_property(self.handle, 0, name.encode(), fmt))
        except Exception:
            self.lib.mpv_terminate_destroy(self.handle)
            self.handle = None
            raise

    def check(self, code):
        if code < 0:
            raise RuntimeError(self.lib.mpv_error_string(code).decode('utf-8', 'replace'))

    def command(self, *args):
        if not self.handle:
            return None
        argv = (c.c_char_p * (len(args) + 1))(*[str(arg).encode('utf-8') for arg in args], None)
        self.sequence += 1
        self.check(self.lib.mpv_command_async(self.handle, self.sequence, argv))
        self.pending[self.sequence] = args[0]
        return self.sequence

    def screenshot(self, path):
        if not self.handle:
            raise RuntimeError('播放内核已关闭。')
        args = (c.c_char_p * 4)(b'screenshot-to-file', str(path).encode('utf-8'), b'video', None)
        self.check(self.lib.mpv_command(self.handle, args))

    def get_property_string(self, name):
        if not self.handle:
            return None
        ptr = self.lib.mpv_get_property_string(self.handle, str(name).encode('utf-8'))
        if not ptr:
            return None
        try:
            return c.string_at(ptr).decode('utf-8', 'replace')
        finally:
            self.lib.mpv_free(ptr)

    def track_list(self):
        raw = self.get_property_string('track-list')
        if not raw:
            return []
        try:
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except ValueError:
            return []

    def load(self, path, start=0):
        self.clear_loop()
        self.values.clear()
        self._loads_pending += 1
        self._active_load_seq = self.command('loadfile', str(path), 'replace', '-1', f'start={max(0, start):.3f}') or 0

    def set_loop(self, a, b):
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in (a, b)) or a < 0 or b <= a:
            raise ValueError('B 点必须晚于 A 点。')
        self.clear_loop()
        self.command('set', 'ab-loop-count', 'inf')
        self.command('set', 'ab-loop-a', a)
        self.command('set', 'ab-loop-b', b)

    def clear_loop(self):
        self.command('set', 'ab-loop-b', 'no')
        self.command('set', 'ab-loop-a', 'no')

    def _command_map(self, mapping):
        if not self.handle or not hasattr(self.lib, 'mpv_command_node'):
            return
        n = len(mapping)
        keys = (c.c_char_p * n)()
        vals = (Node * n)()
        keepalive = []
        for i, (k, v) in enumerate(mapping.items()):
            kb = str(k).encode('utf-8')
            keepalive.append(kb)
            keys[i] = kb
            if isinstance(v, bool):
                vals[i].format = MPV_FORMAT_FLAG
                vals[i].u.flag = 1 if v else 0
            elif isinstance(v, int):
                vals[i].format = MPV_FORMAT_INT64
                vals[i].u.int64 = v
            elif isinstance(v, float):
                vals[i].format = MPV_FORMAT_DOUBLE
                vals[i].u.double_ = v
            else:
                vb = str(v).encode('utf-8')
                keepalive.append(vb)
                vals[i].format = MPV_FORMAT_STRING
                vals[i].u.string = vb
        nlist = NodeList(n, vals, keys)
        root = Node()
        root.format = MPV_FORMAT_NODE_MAP
        root.u.list = c.pointer(nlist)
        self.check(self.lib.mpv_command_node(self.handle, c.byref(root), None))

    def set_osd_overlay(self, overlay_id, data, *, res_x=1280, res_y=720, z=0):
        """Render an ASS events overlay directly onto the video frame without touching disk."""
        if not self.handle:
            return
        self._command_map({
            'name': 'osd-overlay',
            'id': int(overlay_id),
            'format': 'ass-events',
            'data': str(data or ''),
            'res_x': int(res_x),
            'res_y': int(res_y),
            'z': int(z),
        })

    def remove_osd_overlay(self, overlay_id):
        if not self.handle:
            return
        self._command_map({
            'name': 'osd-overlay',
            'id': int(overlay_id),
            'format': 'none',
            'data': '',
        })

    def poll(self):
        events = []
        if not self.handle:
            return events
        for _ in range(1000):
            event = self.lib.mpv_wait_event(self.handle, 0).contents
            if event.id == MPV_EVENT_NONE:
                break
            if event.id == MPV_EVENT_START_FILE:
                if self._loads_pending > 0:
                    self._loads_pending -= 1
                if self._loads_pending == 0:
                    self.values.clear()
            elif event.id == MPV_EVENT_PROPERTY_CHANGE and event.data:
                if self._loads_pending == 0:
                    prop = c.cast(event.data, c.POINTER(Property)).contents
                    prop_name = prop.name.decode() if prop.name else ''
                    if prop.format == MPV_FORMAT_NONE or not prop.data:
                        if prop_name:
                            self.values.pop(prop_name, None)
                    elif prop.format in (MPV_FORMAT_FLAG, MPV_FORMAT_DOUBLE):
                        ctype = c.c_int if prop.format == MPV_FORMAT_FLAG else c.c_double
                        self.values[prop_name] = c.cast(prop.data, c.POINTER(ctype)).contents.value
            elif event.id == MPV_EVENT_FILE_LOADED:
                if self._loads_pending == 0:
                    events.append(('loaded', None))
            elif event.id == MPV_EVENT_END_FILE and event.data:
                if self._loads_pending == 0:
                    info = c.cast(event.data, c.POINTER(EndFile)).contents
                    if info.reason == MPV_END_FILE_REASON_ERROR:
                        events.append(('error', self.lib.mpv_error_string(info.error).decode('utf-8', 'replace')))
            elif event.id == MPV_EVENT_COMMAND_REPLY:
                command = self.pending.pop(event.userdata, None)
                if command == 'loadfile' and event.error < 0:
                    if self._loads_pending > 0:
                        self._loads_pending -= 1
                    if event.userdata == self._active_load_seq:
                        events.append(('error', self.lib.mpv_error_string(event.error).decode('utf-8', 'replace')))
                elif event.error < 0:
                    events.append(('warning', self.lib.mpv_error_string(event.error).decode('utf-8', 'replace')))
        return events

    def close(self):
        if self.handle:
            handle, self.handle = self.handle, None
            self.closed = threading.Thread(target=self.lib.mpv_terminate_destroy, args=(handle,), daemon=True)
            self.closed.start()
        return self.closed
