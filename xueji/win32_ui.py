"""Shared Windows Win32 helpers: DWM dark titlebars and kill-on-close Job Objects."""
import ctypes
import os


def apply_hwnd_titlebar_dark(hwnd, dark=True):
    """Apply Windows 10/11 immersive dark mode titlebar attribute to an HWND."""
    if os.name != 'nt' or not hwnd:
        return False
    try:
        hwnd = int(hwnd)
        val = ctypes.c_int(1 if dark else 0)
        dwm = ctypes.windll.dwmapi
        applied = False
        for attr in (20, 19):
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                applied = True
                break
        if applied:
            swp_flags = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE | NOMOVE | NOZORDER | FRAMECHANGED
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp_flags)
        return applied
    except Exception:
        return False


def apply_tk_titlebar_dark(window, dark=True):
    """Apply Windows dark titlebar to a Tkinter Toplevel/Tk window."""
    if os.name != 'nt' or window is None:
        return False
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        return apply_hwnd_titlebar_dark(hwnd, dark)
    except Exception:
        return False


def apply_webview_titlebar_dark(window, dark=True):
    """Apply Windows dark/light titlebar to a pywebview window."""
    if os.name != 'nt' or window is None:
        return False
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
                hwnd = int(ctypes.windll.user32.FindWindowW(None, title))
        return apply_hwnd_titlebar_dark(hwnd, dark)
    except Exception:
        return False


class ProcessJob:
    """Windows Job Object configured with KILL_ON_JOB_CLOSE so child processes never leak as orphans."""

    def __init__(self):
        self._handle = None
        if os.name != 'nt':
            return
        try:
            kernel32 = ctypes.windll.kernel32
            job = kernel32.CreateJobObjectW(None, None)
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
            ok = kernel32.SetInformationJobObject(
                job,
                9,  # JobObjectExtendedLimitInformation
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if ok:
                self._handle = job
            else:
                kernel32.CloseHandle(job)
        except Exception:
            self._handle = None

    def assign(self, proc):
        if os.name != 'nt' or not self._handle or proc is None:
            return False
        handle = getattr(proc, '_handle', None)
        if not handle:
            return False
        try:
            return bool(ctypes.windll.kernel32.AssignProcessToJobObject(self._handle, int(handle)))
        except Exception:
            return False

    def close(self):
        if os.name != 'nt' or not self._handle:
            return
        handle, self._handle = self._handle, None
        try:
            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass
