"""Windows desktop entrypoint, single instance per catalog directory."""
import argparse
import ctypes
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
import traceback

from xueji.win32_ui import InstanceActivator, enable_dpi_awareness, kernel32_dll, signal_existing_instance, user32_dll

_MAX_ERROR_LOG_BYTES = 2 * 1024 * 1024


def catalog_key(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    identity = directory.stat()
    if identity.st_ino:
        token = f'{identity.st_dev}:{identity.st_ino}'
    else:
        token = os.path.normcase(str(directory.resolve()))
    return hashlib.sha256(token.encode()).hexdigest()[:24]


def _append_error_log(log, exc_type, exc, tb):
    try:
        if log.exists() and log.stat().st_size > _MAX_ERROR_LOG_BYTES:
            rotated = log.with_suffix('.log.old')
            try:
                os.replace(log, rotated)
            except OSError:
                pass
        with log.open('a', encoding='utf8') as stream:
            stream.write(f'\n--- {datetime.now().isoformat(timespec="seconds")} ---\n')
            traceback.print_exception(exc_type, exc, tb, file=stream)
    except OSError:
        pass


def _show_message(title, message, *, error=False):
    if os.name == 'nt':
        try:
            flags = 0x10 if error else 0x40
            u = user32_dll()
            if u is not None:
                u.MessageBoxW(None, str(message), str(title), flags)
                return
        except (OSError, AttributeError):
            pass
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    root.withdraw()
    try:
        (messagebox.showerror if error else messagebox.showinfo)(title, message, parent=root)
    finally:
        root.destroy()


def _run_classic_tk(data_dir, *, instance_identity=None):
    import tkinter as tk
    from tkinter import messagebox
    from xueji.store import Store
    from xueji.app import Application

    store = None
    activator = None
    root = tk.Tk()
    root.withdraw()
    try:
        store = Store(data_dir / 'library.sqlite3')
        Application(root, store)
        icon = Path(getattr(sys, '_MEIPASS', Path(__file__).parent)) / 'assets' / 'app.ico'
        if icon.exists():
            root.iconbitmap(str(icon))

        def handle_error(exc_type, exc, tb):
            log = data_dir / 'error.log'
            if not store.is_source_location(log):
                _append_error_log(log, exc_type, exc, tb)
            messagebox.showerror('操作未完成', f'{exc}\n\n错误记录：{log}', parent=root)

        def _wake_tk():
            try:
                root.after(0, lambda: (root.deiconify(), root.lift(), root.focus_force()))
            except tk.TclError:
                pass

        activator = InstanceActivator(instance_identity, _wake_tk)
        root.report_callback_exception = handle_error
        root.deiconify()
        root.mainloop()
        return 0
    except Exception as exc:
        if store is not None:
            try:
                store.close()
            except Exception:
                pass
        messagebox.showerror('无法启动学迹', f'{exc}\n\n资料目录：{data_dir}', parent=root)
        root.destroy()
        return 1
    finally:
        if activator is not None:
            activator.close()


def main():
    parser = argparse.ArgumentParser(description='学迹 · 本地学习资料库')
    parser.add_argument('--data-dir', type=Path, help='自定义本机存档目录')
    parser.add_argument('--smoke-test', action='store_true', help='使用临时数据执行自检')
    parser.add_argument('--report', type=Path, help='自检结果 JSON 路径')
    parser.add_argument('--classic', action='store_true', help='使用经典 Tkinter 界面启动')
    parser.add_argument('--player-worker', action='store_true', help='内部参数：运行独立暗夜播放器子进程')
    parser.add_argument('--db', type=Path, help='内部参数：播放器子进程数据库路径')
    args = parser.parse_args()
    enable_dpi_awareness()

    if args.player_worker:
        if not args.db:
            return 2
        from xueji.player_worker import run_worker
        return run_worker(args.db)

    if args.smoke_test:
        report_stream = None
        if args.report:
            if args.report.suffix.lower() != '.json':
                if sys.stderr:
                    print('Self-test reports must use a new .json file.', file=sys.stderr)
                return 2
            try:
                report_stream = args.report.open('x', encoding='utf8')
            except OSError:
                if sys.stderr:
                    print('Report already exists or cannot be created; no file was overwritten.', file=sys.stderr)
                return 2
        try:
            try:
                from xueji.smoke import run_smoke
                report = run_smoke()
            except Exception:
                report = {'ok': False, 'error': traceback.format_exc()}
            if report_stream:
                report_stream.write(json.dumps(report, ensure_ascii=False, indent=2))
        finally:
            if report_stream:
                report_stream.close()
        if sys.stdout:
            print(json.dumps(report, ensure_ascii=True))
        return 0 if report['ok'] else 1

    data_dir = args.data_dir or Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'XueJi'
    mutex = None
    kernel = None
    identity = None
    try:
        if os.name == 'nt':
            kernel = kernel32_dll()
            identity = catalog_key(data_dir)
            mutex = kernel.CreateMutexW(None, 0, 'Local\\XueJi-' + identity)
            if not mutex:
                raise OSError('无法创建资料库实例锁。')
            if ctypes.get_last_error() == 183:
                if signal_existing_instance(identity):
                    return 0
                _show_message('学迹已在运行', '这个资料库已经打开，请使用现有的学迹窗口。')
                return 0

        if not args.classic:
            run_desktop = None
            try:
                from xueji.web_desktop import run_desktop
            except ImportError:
                run_desktop = None
            if run_desktop is not None:
                return run_desktop(data_dir, instance_identity=identity)
        return _run_classic_tk(data_dir, instance_identity=identity)
    except Exception as exc:
        log = data_dir / 'error.log'
        _append_error_log(log, type(exc), exc, exc.__traceback__)
        _show_message('无法启动学迹', f'{exc}\n\n资料目录：{data_dir}\n错误记录：{log}', error=True)
        return 1
    finally:
        if mutex and kernel:
            kernel.CloseHandle(mutex)


if __name__ == '__main__':
    sys.exit(main())
