"""Render this app's own window with temporary demo data for visual QA."""
import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path
import struct
import sys
import tempfile
import tkinter as tk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xueji.app import Application
from xueji.scanner import ScanEntry
from xueji.store import Store
from tools.make_icon import png


def capture(root, output):
    user = ctypes.WinDLL('user32', use_last_error=True)
    gdi = ctypes.WinDLL('gdi32', use_last_error=True)
    user.GetParent.argtypes = [wintypes.HWND]
    user.GetParent.restype = wintypes.HWND
    user.GetWindowDC.argtypes = [wintypes.HWND]
    user.GetWindowDC.restype = wintypes.HDC
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi.CreateCompatibleDC.restype = wintypes.HDC
    gdi.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
    gdi.SelectObject.restype = wintypes.HANDLE
    gdi.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    gdi.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi.DeleteDC.argtypes = [wintypes.HDC]

    hwnd = user.GetParent(root.winfo_id()) or root.winfo_id()
    rect = wintypes.RECT()
    if not user.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError('Cannot query window rect')
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        raise OSError('Window has empty size')

    dc = user.GetWindowDC(hwnd)
    if not dc:
        raise OSError('Cannot acquire window DC')
    memory = None
    bitmap = None
    old = None
    try:
        memory = gdi.CreateCompatibleDC(dc)
        bitmap = gdi.CreateCompatibleBitmap(dc, width, height)
        if not memory or not bitmap:
            raise OSError('Cannot create GDI bitmap')
        old = gdi.SelectObject(memory, bitmap)
        if not user.PrintWindow(hwnd, memory, 2):
            raise OSError('Cannot render application window')
        info = ctypes.create_string_buffer(struct.pack('<IiiHHIIiiII', 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0))
        buf = ctypes.create_string_buffer(width * height * 4)
        if not gdi.GetDIBits(memory, bitmap, 0, height, buf, info, 0):
            raise OSError('GetDIBits failed')
        data = bytearray(buf.raw)
        data[0::4], data[2::4] = data[2::4], data[0::4]
        data[3::4] = b'\xff' * (width * height)
        out_path = Path(output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(png(width, height, data))
    finally:
        if memory and old:
            gdi.SelectObject(memory, old)
        if bitmap:
            gdi.DeleteObject(bitmap)
        if memory:
            gdi.DeleteDC(memory)
        user.ReleaseDC(hwnd, dc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', nargs='?', default='docs/preview.png')
    parser.add_argument('--thumbnails', action='store_true')
    parser.add_argument('--small', action='store_true')
    parser.add_argument('--folders', action='store_true')
    parser.add_argument('--favorites', action='store_true')
    args = parser.parse_args()

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (OSError, AttributeError):
        pass
    output = Path(args.output).absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='xueji-preview-') as temp:
        store = Store(Path(temp) / 'library.sqlite3')
        root = None
        try:
            sid = store.add_source('学习移动硬盘', 'E:\\学习资料')
            sid2 = store.add_source('电脑课程库', 'D:\\课程')
            titles = [
                'Python/01 环境准备与学习路线.mp4', 'Python/02 变量与基本数据类型.mp4',
                'Python/03 条件判断与循环.mp4', 'Python/04 函数与模块化设计.mp4',
                'Python/05 实战：自动整理文件.mp4', '数据分析/01 Pandas 入门与数据读取.mkv',
                '数据分析/02 数据清洗与缺失值处理.mkv', '数据分析/03 可视化：讲好数据故事.mkv',
            ]
            store.apply_scan(sid, [ScanEntry(title, (i + 1) * 85000000, 0) for i, title in enumerate(titles)])
            store.apply_scan(sid2, [ScanEntry('设计基础/01 字体与版式的关系.mp4', 450000000, 0), ScanEntry('英语/01 如何构建词汇体系.mp4', 160000000, 0)])
            rows = store.videos(source_id=sid)
            if args.thumbnails:
                import subprocess
                from xueji.thumbnails import find_ffmpeg, extract_frame
                clip = Path(temp) / 'preview.mp4'
                subprocess.run([str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                                '-i', 'testsrc=size=320x180:rate=10', '-t', '1', '-c:v', 'mpeg4', str(clip)],
                               check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                frame = extract_frame(clip)
                for job in store.thumbnail_jobs():
                    store.set_thumbnail(job, frame)
            for i, row in enumerate(rows):
                store.edit_video(
                    row['id'],
                    ['Python' if 'Python' in row['relative_path'] else '数据分析', '入门' if i < 4 else '实战'],
                    '这一课梳理了核心概念与操作方法。\n\n学习重点：\n• 先理解思路，再跟着动手实践\n• 记录遇到的问题，留待复习\n\n下次继续：完成课程中的练习。',
                    '已学' if i < 2 else '在学' if i < 5 else '未学',
                )
            topic = store.add_collection('Python · 从入门到实战')
            store.add_to_collection(topic, [r['id'] for r in rows if 'Python' in r['relative_path']])
            store.add_collection('周末学习清单')
            store.set_favorite([rows[1]['id']], True)
            root = tk.Tk()
            app = Application(root, store)
            root.geometry('1100x690+40+40' if args.small else '1400x820+40+40')
            app.nav.item(f'source:{sid}', open=True)
            app.video_tree.selection_set(str(rows[1]['id']))
            app.on_video_selection()
            if args.folders:
                from xueji.scanner import ScanResult
                store.apply_scan(sid, ScanResult([ScanEntry(title, (i + 1) * 85000000, 0) for i, title in enumerate(titles)], ['Python', '数据分析', '待整理课程']))
                app.refresh_all()
                app.navigate(f'source:{sid}')
                app.video_tree.selection_set(f'folder:{sid}:Python')
                app.on_video_selection()
            if args.favorites:
                store.set_favorite([store.videos(source_id=sid2)[0]['id']], True)
                app.refresh_all()
                app.navigate('favorites')
            app.notice('本机存档已就绪 · 示例界面，未扫描任何实际硬盘')
            root.update()
            root.after(500, root.quit)
            root.mainloop()
            capture(root, output)
        finally:
            if root is not None:
                root.destroy()
            store.close()
    print(output)


if __name__ == '__main__':
    main()
