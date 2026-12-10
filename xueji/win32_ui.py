"""Shared Windows Win32 helpers: 64-bit safe ctypes signatures, DPI awareness, DWM dark titlebars, activation, and Job Objects."""
import ctypes
from ctypes import c_int, c_long, c_uint, c_uint32, c_void_p, c_wchar_p
import os
import threading

_DLL_LOCK = threading.Lock()
_KERNEL32 = None
_USER32 = None
_DWMAPI = None
_SHCORE = None


def kernel32_dll():
    """Return kernel32 WinDLL with explicit 64-bit-safe HANDLE signatures."""
    global _KERNEL32
    if os.name != 'nt':
        return None
    if _KERNEL32 is not None:
        return _KERNEL32
    with _DLL_LOCK:
        if _KERNEL32 is None:
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.CreateJobObjectW.argtypes = [c_void_p, c_wchar_p]
            k.CreateJobObjectW.restype = c_void_p
            k.SetInformationJobObject.argtypes = [c_void_p, c_int, c_void_p, c_uint32]
            k.SetInformationJobObject.restype = c_int
            k.AssignProcessToJobObject.argtypes = [c_void_p, c_void_p]
            k.AssignProcessToJobObject.restype = c_int
            k.CloseHandle.argtypes = [c_void_p]
            k.CloseHandle.restype = c_int
            k.CreateEventW.argtypes = [c_void_p, c_int, c_int, c_wchar_p]
            k.CreateEventW.restype = c_void_p
            k.OpenEventW.argtypes = [c_uint32, c_int, c_wchar_p]
            k.OpenEventW.restype = c_void_p
            k.SetEvent.argtypes = [c_void_p]
            k.SetEvent.restype = c_int
            k.WaitForSingleObject.argtypes = [c_void_p, c_uint32]
            k.WaitForSingleObject.restype = c_uint32
            k.CreateMutexW.argtypes = [c_void_p, c_int, c_wchar_p]
            k.CreateMutexW.restype = c_void_p
            k.ReleaseMutex.argtypes = [c_void_p]
            k.ReleaseMutex.restype = c_int
            _KERNEL32 = k
        return _KERNEL32


def user32_dll():
    """Return user32 WinDLL with explicit 64-bit-safe HWND signatures."""
    global _USER32
    if os.name != 'nt':
        return None
    if _USER32 is not None:
        return _USER32
    with _DLL_LOCK:
        if _USER32 is None:
            u = ctypes.WinDLL('user32', use_last_error=True)
            u.SetWindowPos.argtypes = [c_void_p, c_void_p, c_int, c_int, c_int, c_int, c_uint]
            u.SetWindowPos.restype = c_int
            u.GetParent.argtypes = [c_void_p]
            u.GetParent.restype = c_void_p
            u.FindWindowW.argtypes = [c_wchar_p, c_wchar_p]
            u.FindWindowW.restype = c_void_p
            u.IsWindow.argtypes = [c_void_p]
            u.IsWindow.restype = c_int
            u.IsIconic.argtypes = [c_void_p]
            u.IsIconic.restype = c_int
            u.ShowWindow.argtypes = [c_void_p, c_int]
            u.ShowWindow.restype = c_int
            u.SetForegroundWindow.argtypes = [c_void_p]
            u.SetForegroundWindow.restype = c_int
            u.AllowSetForegroundWindow.argtypes = [c_uint32]
            u.AllowSetForegroundWindow.restype = c_int
            u.MessageBoxW.argtypes = [c_void_p, c_wchar_p, c_wchar_p, c_uint]
            u.MessageBoxW.restype = c_int
            if hasattr(u, 'SetProcessDpiAwarenessContext'):
                u.SetProcessDpiAwarenessContext.argtypes = [c_void_p]
                u.SetProcessDpiAwarenessContext.restype = c_int
            _USER32 = u
        return _USER32


def dwmapi_dll():
    """Return dwmapi WinDLL with explicit 64-bit-safe HWND signatures."""
    global _DWMAPI
    if os.name != 'nt':
        return None
    if _DWMAPI is not None:
        return _DWMAPI
    with _DLL_LOCK:
        if _DWMAPI is None:
            d = ctypes.WinDLL('dwmapi', use_last_error=True)
            d.DwmSetWindowAttribute.argtypes = [c_void_p, c_uint32, c_void_p, c_uint32]
            d.DwmSetWindowAttribute.restype = c_long
            _DWMAPI = d
        return _DWMAPI


def _shcore_dll():
    global _SHCORE
    if os.name != 'nt':
        return None
    if _SHCORE is not None:
        return _SHCORE
    with _DLL_LOCK:
        if _SHCORE is None:
            try:
                s = ctypes.WinDLL('shcore', use_last_error=True)
                s.SetProcessDpiAwareness.argtypes = [c_int]
                s.SetProcessDpiAwareness.restype = c_long
                _SHCORE = s
            except OSError:
                _SHCORE = False
        return _SHCORE or None


def enable_dpi_awareness():
    """Enable Per-Monitor V2 DPI awareness on Windows, falling back gracefully on older builds."""
    if os.name != 'nt':
        return False
    try:
        u = user32_dll()
        if u is not None and hasattr(u, 'SetProcessDpiAwarenessContext'):
            if u.SetProcessDpiAwarenessContext(c_void_p(-4)):  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
                return True
    except (OSError, AttributeError):
        pass
    try:
        s = _shcore_dll()
        if s is not None:
            for level in (2, 1):
                hr = s.SetProcessDpiAwareness(level)
                if hr == 0 or hr == -2147024891:  # S_OK or E_ACCESSDENIED (already set)
                    return True
    except (OSError, AttributeError):
        pass
    return False


def webview_hwnd(window):
    """Extract the native HWND for a pywebview window without assuming 32-bit pointers."""
    if os.name != 'nt' or window is None:
        return 0
    try:
        hwnd = 0
        native = getattr(window, 'native', None)
        if native is not None:
            handle = getattr(native, 'Handle', None)
            if handle is not None:
                hwnd = int(handle.ToInt64()) if hasattr(handle, 'ToInt64') else int(handle)
        if not hwnd:
            title = getattr(window, 'title', '') or ''
            if title:
                u = user32_dll()
                if u is not None:
                    hwnd = int(u.FindWindowW(None, title) or 0)
        return hwnd
    except Exception:
        return 0


def apply_hwnd_titlebar_dark(hwnd, dark=True):
    """Apply Windows 10/11 immersive dark mode titlebar attribute to an HWND."""
    if os.name != 'nt' or not hwnd:
        return False
    try:
        hwnd_ptr = c_void_p(int(hwnd))
        val = c_int(1 if dark else 0)
        dwm = dwmapi_dll()
        u = user32_dll()
        if dwm is None or u is None:
            return False
        applied = False
        for attr in (20, 19):
            if dwm.DwmSetWindowAttribute(hwnd_ptr, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                applied = True
                break
        if applied:
            swp_flags = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE | NOMOVE | NOZORDER | FRAMECHANGED
            u.SetWindowPos(hwnd_ptr, None, 0, 0, 0, 0, swp_flags)
        return applied
    except Exception:
        return False


def apply_tk_titlebar_dark(window, dark=True):
    """Apply Windows dark titlebar to a Tkinter Toplevel/Tk window."""
    if os.name != 'nt' or window is None:
        return False
    try:
        window.update_idletasks()
        u = user32_dll()
        wid = int(window.winfo_id())
        parent = u.GetParent(c_void_p(wid)) if u is not None else 0
        hwnd = int(parent) if parent else wid
        return apply_hwnd_titlebar_dark(hwnd, dark)
    except Exception:
        return False


def apply_webview_titlebar_dark(window, dark=True):
    """Apply Windows dark/light titlebar to a pywebview window."""
    return apply_hwnd_titlebar_dark(webview_hwnd(window), dark)


def activate_hwnd(hwnd):
    """Restore (if minimized) and bring an existing Win32 window to the foreground."""
    if os.name != 'nt' or not hwnd:
        return False
    try:
        u = user32_dll()
        if u is None:
            return False
        hwnd_ptr = c_void_p(int(hwnd))
        if not u.IsWindow(hwnd_ptr):
            return False
        u.ShowWindow(hwnd_ptr, 9 if u.IsIconic(hwnd_ptr) else 5)  # SW_RESTORE / SW_SHOW
        u.SetForegroundWindow(hwnd_ptr)
        return True
    except Exception:
        return False


def activate_webview_window(window):
    """Restore and focus a pywebview desktop window when a second instance launches."""
    return activate_hwnd(webview_hwnd(window))


def signal_existing_instance(identity):
    """Wake an already-running instance via its named Win32 event; returns True if signaled."""
    if os.name != 'nt' or not identity:
        return False
    try:
        k = kernel32_dll()
        u = user32_dll()
        if k is None or u is None:
            return False
        u.AllowSetForegroundWindow(0xFFFFFFFF)
        ev = k.OpenEventW(0x0002, 0, 'Local\\XueJi-Wake-' + str(identity))  # EVENT_MODIFY_STATE
        if not ev:
            return False
        try:
            return bool(k.SetEvent(ev))
        finally:
            k.CloseHandle(ev)
    except Exception:
        return False


class InstanceActivator:
    """Listens on a per-catalog named Win32 event so duplicate launches restore the active window."""

    def __init__(self, identity, on_activate):
        self._handle = None
        self._stop = threading.Event()
        self._thread = None
        self._on_activate = on_activate
        if os.name != 'nt' or not identity or on_activate is None:
            return
        try:
            k = kernel32_dll()
            if k is None:
                return
            ev = k.CreateEventW(None, 0, 0, 'Local\\XueJi-Wake-' + str(identity))
            if not ev:
                return
            self._handle = ev
            self._thread = threading.Thread(target=self._wait_loop, daemon=True)
            self._thread.start()
        except Exception:
            self.close()

    def _wait_loop(self):
        k = kernel32_dll()
        while not self._stop.is_set() and self._handle:
            res = k.WaitForSingleObject(self._handle, 400)
            if self._stop.is_set():
                break
            if res == 0:  # WAIT_OBJECT_0
                try:
                    self._on_activate()
                except Exception:
                    pass

    def close(self):
        self._stop.set()
        handle, self._handle = self._handle, None
        thread, self._thread = self._thread, None
        k = kernel32_dll()
        if handle and k is not None:
            try:
                k.SetEvent(handle)
            except Exception:
                pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        if handle and k is not None:
            try:
                k.CloseHandle(handle)
            except Exception:
                pass


class ProcessJob:
    """Windows Job Object configured with KILL_ON_JOB_CLOSE so child processes never leak as orphans."""

    def __init__(self):
        self._handle = None
        if os.name != 'nt':
            return
        try:
            k = kernel32_dll()
            job = k.CreateJobObjectW(None, None)
            if not job:
                return

            class _IO_COUNTERS(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in (
                    'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                    'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount',
                )]

            class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ('PerProcessUserTimeLimit', ctypes.c_int64),
                    ('PerJobUserTimeLimit', ctypes.c_int64),
                    ('LimitFlags', ctypes.c_uint32),
                    ('MinimumWorkingSetSize', ctypes.c_size_t),
                    ('MaximumWorkingSetSize', ctypes.c_size_t),
                    ('ActiveProcessLimit', ctypes.c_uint32),
                    ('Affinity', ctypes.c_size_t),
                    ('PriorityClass', ctypes.c_uint32),
                    ('SchedulingClass', ctypes.c_uint32),
                ]

            class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ('BasicLimitInformation', _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ('IoInfo', _IO_COUNTERS),
                    ('ProcessMemoryLimit', ctypes.c_size_t),
                    ('JobMemoryLimit', ctypes.c_size_t),
                    ('PeakProcessMemoryUsed', ctypes.c_size_t),
                    ('PeakJobMemoryUsed', ctypes.c_size_t),
                ]

            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = k.SetInformationJobObject(
                job,
                9,  # JobObjectExtendedLimitInformation
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if ok:
                self._handle = job
            else:
                k.CloseHandle(job)
        except Exception:
            self._handle = None

    def assign(self, proc):
        if os.name != 'nt' or not self._handle or proc is None:
            return False
        handle = getattr(proc, '_handle', None)
        if not handle:
            return False
        try:
            k = kernel32_dll()
            return bool(k.AssignProcessToJobObject(self._handle, c_void_p(int(handle))))
        except Exception:
            return False

    def close(self):
        if os.name != 'nt' or not self._handle:
            return
        handle, self._handle = self._handle, None
        try:
            k = kernel32_dll()
            k.CloseHandle(handle)
        except Exception:
            pass
