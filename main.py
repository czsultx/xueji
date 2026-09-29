"""Windows desktop entrypoint, single instance per catalog directory."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox
import traceback


def catalog_key(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    identity = directory.stat()
    return hashlib.sha256(f'{identity.st_dev}:{identity.st_ino}'.encode()).hexdigest()[:24]


def main():
    parser = argparse.ArgumentParser(description='学迹 · 本地学习资料库')
    parser.add_argument('--data-dir', type=Path, help='自定义本机存档目录')
    parser.add_argument('--smoke-test', action='store_true', help='使用临时数据执行自检')
    parser.add_argument('--report', type=Path, help='自检结果 JSON 路径')
    args = parser.parse_args()
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (OSError, AttributeError):
        pass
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
            from xueji.smoke import run_smoke
            report = run_smoke()
        except Exception:
            report = {'ok': False, 'error': traceback.format_exc()}
        if report_stream:
            with report_stream:
                report_stream.write(json.dumps(report, ensure_ascii=False, indent=2))
        if sys.stdout:
            print(json.dumps(report, ensure_ascii=True))
        return 0 if report['ok'] else 1
    data_dir = args.data_dir or Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'XueJi'
    mutex = None
    root = tk.Tk()
    root.withdraw()
    try:
        if os.name == 'nt':
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel.CreateMutexW.restype = ctypes.c_void_p
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            identity = catalog_key(data_dir)
            mutex = kernel.CreateMutexW(None, False, 'Local\\XueJi-' + identity)
            if not mutex:
                raise OSError('无法创建资料库实例锁。')
            if ctypes.get_last_error() == 183:
                messagebox.showinfo('学迹已在运行', '这个资料库已经打开，请使用现有的学迹窗口。', parent=root)
                root.destroy()
                return 0
        from xueji.store import Store
        from xueji.app import Application
        store = Store(data_dir / 'library.sqlite3')
        app = Application(root, store)
        icon = Path(getattr(sys, '_MEIPASS', Path(__file__).parent)) / 'assets' / 'app.ico'
        if icon.exists():
            root.iconbitmap(str(icon))

        def handle_error(exc_type, exc, tb):
            log = data_dir / 'error.log'
            try:
                with log.open('a', encoding='utf8') as stream:
                    traceback.print_exception(exc_type, exc, tb, file=stream)
            except OSError:
                pass
            messagebox.showerror('操作未完成', f'{exc}\n\n错误记录：{log}', parent=root)

        root.report_callback_exception = handle_error
        root.deiconify()
        root.mainloop()
        return 0
    except Exception as exc:
        messagebox.showerror('无法启动学迹', f'{exc}\n\n资料目录：{data_dir}', parent=root)
        root.destroy()
        return 1
    finally:
        if mutex:
            kernel.CloseHandle(mutex)


if __name__ == '__main__':
    sys.exit(main())
