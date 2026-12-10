"""Cached images and explicit, cancellable frame extraction."""
import base64
from concurrent.futures import ThreadPoolExecutor
import gc
from collections import OrderedDict
import os
import queue
import threading
import tkinter as tk
from tkinter import ttk

from .paths import resolve_video
from .thumbnails import ThumbnailCancelled, extract_frame, find_ffmpeg, to_tk_png


class ThumbnailUI:
    def init_images(self):
        self.thumbnail_images = OrderedDict()
        self.thumbnail_variants = OrderedDict()
        self.image_pending = False
        self.image_job = None
        self.root.bind('<Destroy>', self.cancel_image_callback, add='+')
        self.placeholder = tk.PhotoImage(width=86, height=48)
        self.placeholder.put('#E6ECEF', to=(0, 0, 86, 48))
        self.placeholder.put('#9AACB5', to=(34, 15, 52, 33))
        self.detail_photo = None

    def clear_image_caches(self):
        self.thumbnail_images.clear()
        self.thumbnail_variants.clear()

    def cached_image(self, video_id):
        if video_id not in self.thumbnail_images:
            data = self.store.thumbnail(video_id)
            images = None
            if data:
                try:
                    png_bytes = to_tk_png(data)
                    full = tk.PhotoImage(data=base64.b64encode(png_bytes))
                    images = (full, full.subsample(3))
                except (tk.TclError, OSError, ValueError):
                    pass
            self.thumbnail_images[video_id] = images
        self.thumbnail_images.move_to_end(video_id)
        while len(self.thumbnail_images) > 320:
            self.thumbnail_images.popitem(last=False)
        return self.thumbnail_images[video_id]

    def cached_variant(self, video_id, factor):
        key = (video_id, factor)
        if key in self.thumbnail_variants:
            self.thumbnail_variants.move_to_end(key)
            return self.thumbnail_variants[key]
        images = self.cached_image(video_id)
        if not images:
            return None
        photo = images[0].subsample(factor)
        self.thumbnail_variants[key] = photo
        while len(self.thumbnail_variants) > 512:
            self.thumbnail_variants.popitem(last=False)
        return photo

    def schedule_images(self, *_):
        if not self.image_pending:
            self.image_pending = True
            self.image_job = self.root.after_idle(self.show_visible_images)

    def cancel_image_callback(self, event):
        if event.widget == self.root and self.search_job is not None:
            self.root.after_cancel(self.search_job)
            self.search_job = None
        if event.widget == self.root and self.image_job is not None:
            self.root.after_cancel(self.image_job)
            self.image_job = None

    def show_visible_images(self):
        self.image_job = None
        self.image_pending = False
        if getattr(self, 'gallery_mode', False):
            return
        visible = {self.video_tree.identify_row(y)
                   for y in range(0, self.video_tree.winfo_height(), 20)}
        for item in visible:
            if item in self.rows:
                images = self.cached_image(int(item))
                self.video_tree.item(item, image=images[1] if images else self.placeholder)

    def show_detail_image(self, video_id=None):
        images = self.cached_image(video_id) if video_id is not None else None
        self.detail_photo = images[0] if images else None
        self.detail_image.configure(image=self.detail_photo or '',
                                    text='' if images or video_id is None else '尚未缓存画面\n接入硬盘后点击“补充图片”')

    def generate_thumbnails(self, sid=None, video_ids=None, force=False, announce=True):
        if self.scan_active:
            return
        self.flush_editor()
        if sid is None and video_ids is None:
            sid = self.choose_source()
            if sid is None:
                return
        jobs = self.store.thumbnail_jobs(source_id=sid, video_ids=video_ids, force=force)
        if not jobs:
            if announce:
                self.notice('没有需要补充的图片。可在“更多”中重新生成所选视频画面。')
            return
        try:
            find_ffmpeg()
        except OSError as exc:
            self.notice(str(exc))
            return
        self.scan_active = True
        cancelled = threading.Event()
        self.cancel_scan = cancelled.set
        events = queue.Queue(maxsize=4)
        window = tk.Toplevel(self.root)
        window.title('缓存视频画面')
        window.transient(self.root)
        box = ttk.Frame(window, padding=24)
        box.pack()
        text = tk.StringVar(value=f'准备处理 {len(jobs)} 个视频…')
        ttk.Label(box, textvariable=text, width=55, wraplength=440).pack()
        ttk.Label(box, text='只读取原视频，图片存入本机资料库。\n取消后已生成的图片会保留。').pack(pady=12)
        bar = ttk.Progressbar(box, maximum=len(jobs), length=440)
        bar.pack()
        ttk.Button(box, text='取消', command=cancelled.set).pack(pady=(12, 0))
        window.protocol('WM_DELETE_WINDOW', cancelled.set)
        window.grab_set()

        def post(event):
            while not cancelled.is_set():
                try:
                    events.put(event, timeout=.1)
                    return
                except queue.Full:
                    pass

        finished = threading.Event()
        workers = min(4, max(1, (os.cpu_count() or 2) // 2), len(jobs))

        def run_job(job):
            if cancelled.is_set():
                return
            try:
                path = resolve_video(job['root'], job['relative_path'])
                info = path.stat()
                if info.st_size != job['size'] or info.st_mtime != job['modified']:
                    raise ValueError('文件已变化，请手动更新目录')
                data = extract_frame(path, cancelled.is_set, duration=job.get('duration') or None)
                post((job, data))
            except ThumbnailCancelled:
                return
            except Exception:
                post((job, None))

        def worker():
            try:
                if workers == 1:
                    for job in jobs:
                        if cancelled.is_set():
                            break
                        run_job(job)
                else:
                    pool = ThreadPoolExecutor(max_workers=workers)
                    try:
                        futures = [pool.submit(run_job, job) for job in jobs]
                        for fut in futures:
                            if cancelled.is_set():
                                break
                            fut.result()
                    finally:
                        aborted = cancelled.is_set()
                        pool.shutdown(wait=not aborted, cancel_futures=aborted)
            finally:
                finished.set()

        counts = [0, 0]

        def poll():
            if not self.root.winfo_exists():
                cancelled.set()
                return
            drained = []
            for _ in range(25):
                try:
                    drained.append(events.get_nowait())
                except queue.Empty:
                    break
            if drained:
                last_name = drained[-1][0]['name']
                valid = [(job, data) for job, data in drained if data is not None]
                batch_saved = 0
                if valid:
                    try:
                        if hasattr(self.store, 'set_thumbnails_batch'):
                            batch_saved = int(self.store.set_thumbnails_batch(valid))
                        else:
                            batch_saved = sum(1 for job, data in valid if self.store.set_thumbnail(job, data))
                    except Exception:
                        batch_saved = 0
                counts[0] += batch_saved
                counts[1] += len(drained) - batch_saved
                bar['value'] = sum(counts)
                text.set(f'{sum(counts)} / {len(jobs)} · {last_name}')
            if finished.is_set() and events.empty():
                window.grab_release()
                window.destroy()
                self.scan_active = False
                self.clear_image_caches()
                self.refresh_videos()
                self.notice(f'图片缓存{"已取消" if cancelled.is_set() else "完成"}：保存 {counts[0]} 张，未能读取 {counts[1]} 个。已缓存图片可离线查看。')
            else:
                self.root.after(80, poll)

        # Dispose of old Tk callback cycles on their owning UI thread.
        gc.collect()
        threading.Thread(target=worker, daemon=True).start()
        self.root.after(80, poll)
