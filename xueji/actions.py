"""User-initiated actions; only scanning/opening touches source disks."""
from functools import wraps
import os
import gc
from pathlib import Path
import queue
import re
import sqlite3
import subprocess
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from . import __version__
from .dialogs import ChoiceDialog, DiscoverFoldersDialog, MoveSourceDialog, NotesDialog, SourceDialog, TagDialog, TextDialog
from .paths import resolve_video, normalize_relative
from .scanner import ScanCancelled, VIDEO_EXTENSIONS, dedupe_folder_paths, resolve_source_folder, scan, scan_subfolders
from .source_move import MoveCancelled, fmt_bytes, move_source as run_move_source
from .store import STATES, Store


def split_tags(value):
    return [part.strip() for part in re.split(r'[,，;；\n]+', value) if part.strip()]


def guarded(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except (ValueError, OSError, sqlite3.Error) as exc:
            messagebox.showerror('操作未完成', str(exc), parent=self.root)
            return None
    return run


class Actions:
    def selected_ids(self):
        return [int(item) for item in self.video_tree.selection() if item in self.rows]

    def selected_folders(self):
        return [(folder['source_id'], folder['relative_path']) for item in self.video_tree.selection()
                if (folder := self.folder_rows.get(item)) and folder['relative_path']]

    @guarded
    def pin_folders(self, pinned):
        self.store.mark_folders(self.selected_folders(), 'pinned', pinned)
        self.refresh_all()

    def choose_source(self):
        sid = self.scope.get('source_id')
        if sid is not None:
            return sid
        ids = self.selected_ids()
        if ids:
            return self.store.video(ids[0])['source_id']
        sources = self.store.sources()
        if not sources:
            messagebox.showinfo('还没有资料源', '先添加一个资料源，再手动更新目录。', parent=self.root)
            return None
        if len(sources) == 1:
            return sources[0]['id']
        return ChoiceDialog(self.root, '选择资料源', '选择要操作的资料源', [(s['id'], s['name']) for s in sources]).result

    @guarded
    def add_source(self):
        self.flush_editor()
        result = SourceDialog(self.root).result
        if result:
            name, root, start_scan = result
            sid = self.store.add_source(name, root)
            self.refresh_all()
            self.navigate(f'source:{sid}')
            self.notice('资料源已保存。目录只会在手动扫描时更新。')
            if start_scan:
                self.scan_source(sid)

    @guarded
    def edit_source(self):
        self.flush_editor()
        sid = self.choose_source()
        if sid is None:
            return
        result = SourceDialog(self.root, self.store.source(sid)).result
        if result:
            self.store.update_source(sid, result[0], result[1])
            self.refresh_all()
            self.notice('资料源已修改，标签、专题和相对路径保持不变。')

    @guarded
    def remove_source(self):
        self.flush_editor()
        sid = self.choose_source()
        if sid is None:
            return
        source = self.store.source(sid)
        if messagebox.askyesno('移除资料源存档', f'移除“{source["name"]}”的目录、标签、备注及专题引用？\n\n原硬盘里的文件不会被删除。建议先导出备份。', parent=self.root):
            self.edit_id = None
            self.close_player()
            self.store.delete_source(sid)
            self.scope = {}
            self.current_nav = 'all'
            self.refresh_all()

    def _open_progress_modal(self, title, heading, detail, initial_text, on_cancel):
        window = tk.Toplevel(self.root)
        window.title(title)
        window.transient(self.root)
        window.resizable(False, False)
        box = ttk.Frame(window, padding=26)
        box.pack(fill='both', expand=True)
        ttk.Label(box, text=heading, style='Heading.TLabel').pack(anchor='w')
        ttk.Label(box, text=detail, wraplength=470, style='Muted.TLabel').pack(anchor='w', pady=(8, 14))
        progress_text = tk.StringVar(value=initial_text)
        ttk.Label(box, textvariable=progress_text, wraplength=470).pack(anchor='w', pady=(0, 12))
        bar = ttk.Progressbar(box, mode='indeterminate', length=470)
        bar.pack(fill='x')
        bar.start()
        ttk.Button(box, text='取消', command=on_cancel).pack(anchor='e', pady=(18, 0))
        window.protocol('WM_DELETE_WINDOW', on_cancel)
        window.update_idletasks()
        window.geometry(f'+{self.root.winfo_rootx()+200}+{self.root.winfo_rooty()+160}')
        window.grab_set()
        return window, progress_text, bar

    @guarded
    def scan_source(self, sid=None):
        self.flush_editor()
        if self.scan_active:
            return
        sid = sid if sid is not None else self.choose_source()
        if sid is None:
            return
        source = self.store.source(sid)
        self.scan_active = True
        cancelled = threading.Event()
        self.cancel_scan = cancelled.set
        events = queue.Queue()

        def cancel():
            cancelled.set()
            progress_text.set('正在取消，原存档将保持不变…')

        window, progress_text, bar = self._open_progress_modal(
            '手动更新目录',
            f'正在扫描 · {source["name"]}',
            source['root'],
            '正在查找视频，原存档暂不修改…',
            cancel,
        )

        cached_media = self.store.media_cache(sid)

        def worker():
            try:
                entries = scan(source['root'], cancelled.is_set, lambda count: events.put(('progress', count)), cached_media=cached_media)
                events.put(('done', entries))
            except Exception as exc:
                events.put(('error', exc))

        def poll():
            if not self.root.winfo_exists():
                cancelled.set()
                return
            try:
                while True:
                    kind, value = events.get_nowait()
                    if kind == 'progress':
                        progress_text.set(f'已找到 {value:,} 个视频…')
                        continue
                    bar.stop()
                    window.grab_release()
                    window.destroy()
                    self.scan_active = False
                    if cancelled.is_set() or isinstance(value, ScanCancelled):
                        self.notice('扫描已取消，原存档保持不变。')
                    elif kind == 'error':
                        messagebox.showwarning('目录未更新', f'{value}\n\n原存档保持不变。请确认硬盘已连接且目录可访问。', parent=self.root)
                    else:
                        try:
                            result = self.store.apply_scan(sid, value)
                            self.refresh_all()
                            skipped = getattr(value, 'skipped', 0)
                            skip_note = f'，跳过 {skipped} 个无权限项' if skipped else ''
                            self.notice(f'存档已更新：发现 {result["found"]:,} 个视频，新增 {result["new"]:,} 个，上次扫描未找到 {result["missing"]:,} 个{skip_note}。')
                            self.generate_thumbnails(sid=sid, announce=False)
                        except (ValueError, sqlite3.Error) as exc:
                            messagebox.showerror('保存失败', f'{exc}\n原存档保持不变。', parent=self.root)
                    return
            except queue.Empty:
                self.root.after(100, poll)

        gc.collect()
        threading.Thread(target=worker, daemon=True).start()
        self.root.after(100, poll)

    @guarded
    def scan_folders(self, sid=None, folders=None):
        self.flush_editor()
        if self.scan_active:
            return
        sid = sid if sid is not None else self.choose_source()
        if sid is None or not folders:
            return
        source = self.store.source(sid)
        resolved = [resolve_source_folder(source['root'], item) for item in folders]
        if any(rel == '' for rel in resolved):
            self.scan_source(sid)
            return
        clean_folders = dedupe_folder_paths(resolved)
        self.scan_active = True
        cancelled = threading.Event()
        self.cancel_scan = cancelled.set
        events = queue.Queue()

        def cancel():
            cancelled.set()
            progress_text.set('正在取消，原存档将保持不变…')

        label = clean_folders[0] if len(clean_folders) == 1 else f'{clean_folders[0]} 等 {len(clean_folders)} 个文件夹'
        window, progress_text, bar = self._open_progress_modal(
            '局部更新目录',
            f'正在局部扫描 · {source["name"]}',
            label,
            '正在查找指定文件夹中的视频，其余目录保持不变…',
            cancel,
        )
        cached_media = self.store.media_cache(sid)

        def worker():
            try:
                snapshots = scan_subfolders(
                    source['root'],
                    clean_folders,
                    cached_media=cached_media,
                    cancelled=cancelled.is_set,
                    progress=lambda count, folder='': events.put(('progress', (count, folder))),
                )
                events.put(('done', snapshots))
            except Exception as exc:
                events.put(('error', exc))

        def poll():
            if not self.root.winfo_exists():
                cancelled.set()
                return
            try:
                while True:
                    kind, value = events.get_nowait()
                    if kind == 'progress':
                        count, folder = value
                        progress_text.set(f'已找到 {count:,} 个视频' + (f' · {folder}' if folder else '') + '…')
                        continue
                    bar.stop()
                    window.grab_release()
                    window.destroy()
                    self.scan_active = False
                    if cancelled.is_set() or isinstance(value, ScanCancelled):
                        self.notice('局部扫描已取消，原存档保持不变。')
                    elif kind == 'error':
                        messagebox.showwarning('局部扫描未完成', f'{value}\n\n原存档保持不变。', parent=self.root)
                    else:
                        try:
                            result = self.store.apply_folder_scans(sid, value)
                            self.refresh_all()
                            skipped = result.get('skipped', 0)
                            skip_note = f'，跳过 {skipped} 个无权限项' if skipped else ''
                            self.notice(
                                f'局部扫描完成：更新 {len(result["folders"])} 个文件夹，发现 {result["found"]:,} 个视频，'
                                f'新增 {result["new"]:,} 个，未找到 {result["missing"]:,} 个{skip_note}。'
                            )
                            if result.get('new_video_ids'):
                                self.generate_thumbnails(video_ids=result['new_video_ids'], announce=False)
                        except (ValueError, sqlite3.Error) as exc:
                            messagebox.showerror('保存失败', f'{exc}\n原存档保持不变。', parent=self.root)
                    return
            except queue.Empty:
                self.root.after(100, poll)

        gc.collect()
        threading.Thread(target=worker, daemon=True).start()
        self.root.after(100, poll)

    @guarded
    def discover_and_scan_folders(self, sid=None, base_folder=''):
        self.flush_editor()
        if self.scan_active:
            return
        sid = sid if sid is not None else self.choose_source()
        if sid is None:
            return
        dlg = DiscoverFoldersDialog(self.root, self.store, sid, base_folder=base_folder)
        if not dlg.result:
            return
        if '' in dlg.result:
            self.scan_source(sid)
            return
        self.scan_folders(sid, dlg.result)

    @guarded
    def pick_and_scan_folder(self, sid=None):
        self.flush_editor()
        if self.scan_active:
            return
        sid = sid if sid is not None else self.choose_source()
        if sid is None:
            return
        source = self.store.source(sid)
        picked = filedialog.askdirectory(
            parent=self.root,
            title='选择要扫描的文件夹（必须位于此资料源内）',
            initialdir=source['root'],
        )
        if not picked:
            return
        rel = resolve_source_folder(source['root'], picked)
        if rel == '':
            self.scan_source(sid)
            return
        self.scan_folders(sid, [rel])

    @guarded
    def move_source(self, sid=None):
        self.flush_editor()
        if self.scan_active:
            self.notice('已有后台任务正在进行中，请稍候。')
            return
        sid = sid if sid is not None else self.choose_source()
        if sid is None:
            return
        dlg = MoveSourceDialog(self.root, self.store, sid)
        if not dlg.result:
            return
        dest_parent, folder_name, auto_backup = dlg.result
        source = self.store.source(sid)
        self.close_player()
        self.scan_active = True
        cancelled = threading.Event()
        self.cancel_scan = cancelled.set
        events = queue.Queue()

        def cancel():
            cancelled.set()
            progress_text.set('正在取消，若处于复制阶段将回滚清理目标目录…')

        window, progress_text, bar = self._open_progress_modal(
            '移动资料源',
            f'正在移动资料源 · {source["name"]}',
            f'{source["root"]}  →  {dest_parent}',
            '正在准备移动并校验目录…',
            cancel,
        )
        db_path = self.store.path

        def worker():
            worker_store = None
            try:
                worker_store = Store(db_path, initialize_schema=False)
                res = run_move_source(
                    worker_store,
                    sid,
                    dest_parent,
                    folder_name,
                    auto_backup=auto_backup,
                    cancelled=cancelled.is_set,
                    progress=lambda info: events.put(('progress', info)),
                )
                events.put(('done', res))
            except Exception as exc:
                events.put(('error', exc))
            finally:
                if worker_store is not None:
                    worker_store.close(checkpoint=False)

        def poll():
            if not self.root.winfo_exists():
                cancelled.set()
                return
            try:
                while True:
                    kind, value = events.get_nowait()
                    if kind == 'progress':
                        phase = value.get('phase')
                        if phase == 'committing':
                            progress_text.set('正在写入资料库并校准存档…')
                        elif phase == 'moving':
                            progress_text.set(f'正在同盘迁移 {source["name"]}…')
                        else:
                            progress_text.set(
                                f'正在复制 {value.get("files_done", 0)}/{value.get("files_total", 0)} · '
                                f'{fmt_bytes(value.get("bytes_done", 0))} / {fmt_bytes(value.get("bytes_total", 0))}'
                            )
                        continue
                    bar.stop()
                    window.grab_release()
                    window.destroy()
                    self.scan_active = False
                    if cancelled.is_set() or isinstance(value, MoveCancelled):
                        self.notice('资料源移动已取消，原目录和存档均未修改。')
                    elif kind == 'error':
                        messagebox.showerror('移动资料源失败', f'{value}\n\n原资料源保持不变。', parent=self.root)
                    else:
                        self.edit_id = None
                        self.scope = {}
                        self.current_nav = 'all'
                        self.refresh_all(clear_images=True)
                        if value['mode'] == 'merge':
                            target_key = f"folder:{value['target_source_id']}:{value['dest_prefix']}"
                            if self.nav.exists(target_key):
                                self.navigate(target_key)
                            else:
                                self.navigate(f"source:{value['target_source_id']}")
                            extra = f'，新增录入 {value["new_videos"]} 个' if value.get('new_videos') else ''
                            self.notice(f'已合并到「{value["target_source_name"]} / {value["dest_prefix"]}」（迁移 {value["moved_videos"]} 个{extra}）。')
                        else:
                            src_key = f"source:{value['target_source_id']}"
                            if self.nav.exists(src_key):
                                self.navigate(src_key)
                            self.notice(f'资料源已移至 {value["target_dir"]}。')
                        if value.get('cleanup_warning'):
                            messagebox.showwarning('原目录未完全清理', value['cleanup_warning'], parent=self.root)
                    return
            except queue.Empty:
                self.root.after(100, poll)

        gc.collect()
        threading.Thread(target=worker, daemon=True).start()
        self.root.after(100, poll)

    @guarded
    def save_details(self):
        self.flush_editor()
        self.refresh_nav()
        self.refresh_stats()
        self.notice('修改已保存到本机。无需连接资料硬盘。')

    @guarded
    def edit_notes(self):
        ids = self.selected_ids()
        if len(ids) != 1:
            return
        self.flush_editor()
        video = self.store.video(ids[0])
        result = NotesDialog(self.root, video['name'], initial=video['notes']).result
        if result is not None:
            self.flush_editor()
            self.store.set_notes(video['id'], result)
            self.refresh_videos()
            self.notice('备注已独立保存到本机，标签保持不变。')

    @guarded
    def batch_tags(self):
        ids = self.selected_ids()
        folders = self.selected_folders()
        if not ids and not folders:
            return
        self.flush_editor()
        result = TagDialog(self.root, [tag for tag, _ in self.store.tags()], batch=True).result
        if result:
            self.store.tag_folders(folders, result)
            if ids:
                self.store.add_tags(ids, result)
            self.refresh_all()
            self.notice(f'已为 {len(ids)+len(folders)} 项添加标签。')

    @guarded
    def choose_tags(self):
        folders = self.selected_folders()
        if folders and len(self.video_tree.selection()) == 1:
            item = self.folder_rows[self.video_tree.selection()[0]]
            result = TagDialog(self.root, [tag for tag, _ in self.store.tags()], initial=item.get('tags', [])).result
            if result is not None:
                self.store.tag_folders(folders, result, replace=True)
                self.refresh_all()
            return
        ids = self.selected_ids()
        if len(ids) != 1:
            return
        self.flush_editor()
        video = self.store.video(ids[0])
        result = TagDialog(self.root, [tag for tag, _ in self.store.tags()], initial=video['tags']).result
        if result is not None:
            self.tags_var.set('，'.join(result))
            self.refresh_all()
            self.notice('标签已保存。')

    @guarded
    def toggle_favorite(self):
        self.batch_favorite(True)

    @guarded
    def batch_favorite(self, favorite):
        ids = self.selected_ids()
        folders = self.selected_folders()
        if ids or folders:
            self.flush_editor()
            if favorite:
                self.store.add_like(ids,folders)
            else:
                self.store.mark_folders(folders,'favorite',False)
                self.store.set_favorite(ids,False)
            self.refresh_all()

    @guarded
    def batch_state(self):
        ids = self.selected_ids()
        if not ids:
            return
        self.flush_editor()
        state = ChoiceDialog(self.root, '设置学习状态', f'修改选中的 {len(ids)} 个视频', [(s, s) for s in STATES]).result
        if state:
            self.store.set_state(ids, state)
            self.refresh_all()

    @guarded
    def new_collection(self):
        self.flush_editor()
        name = TextDialog(self.root, '新建专题', '创建课程或学习路线，可加入不同硬盘的视频。').result
        if name:
            tid = self.store.add_collection(name)
            self.refresh_all()
            self.navigate(f'collection:{tid}')
            self.notice('专题已创建。选择视频后，点击“加入专题”。')

    def choose_collection(self):
        tid = self.scope.get('collection_id')
        if tid is not None:
            return tid
        topics = self.store.collections()
        if not topics:
            return None
        return ChoiceDialog(self.root, '选择专题', '选择要操作的专题', [(t['id'], t['name']) for t in topics]).result

    @guarded
    def rename_collection(self):
        tid = self.choose_collection()
        if tid is None:
            return
        topic = next(t for t in self.store.collections() if t['id'] == tid)
        name = TextDialog(self.root, '重命名专题', '专题名称', topic['name']).result
        if name:
            self.store.rename_collection(tid, name)
            self.refresh_all()

    @guarded
    def delete_collection(self):
        tid = self.choose_collection()
        if tid is not None and messagebox.askyesno('删除专题', '删除该专题及其引用？视频存档、标签和原文件都会保留。', parent=self.root):
            self.store.delete_collection(tid)
            self.scope = {}
            self.current_nav = 'all'
            self.refresh_all()

    @guarded
    def add_to_collection(self):
        ids = self.selected_ids()
        if not ids:
            return
        self.flush_editor()
        topics = self.store.collections()
        if not topics:
            name = TextDialog(self.root, '新建专题', '先为这组视频创建一个专题').result
            if not name:
                return
            tid = self.store.add_collection(name)
        else:
            tid = ChoiceDialog(self.root, '加入专题', f'将 {len(ids)} 个视频加入专题，原文件保持不变。', [(t['id'], t['name']) for t in topics]).result
        if tid is not None:
            self.store.add_to_collection(tid, ids)
            self.refresh_all()
            self.notice(f'已将 {len(ids)} 个视频加入专题。')

    @guarded
    def remove_from_collection(self):
        tid = self.scope.get('collection_id')
        ids = self.selected_ids()
        if tid is not None and ids:
            self.flush_editor()
            self.store.remove_from_collection(tid, ids)
            self.refresh_all()

    @guarded
    def move_topic_video(self, direction):
        ids = self.selected_ids()
        tid = self.scope.get('collection_id')
        if tid is not None and len(ids) == 1:
            self.flush_editor()
            self.store.move_in_collection(tid, ids[0], direction)
            self.refresh_videos()

    def open_video_by_id(self, video_id, *, folder=False, external=False, parent=None, start_at=None):
        owner = parent or self.root
        video = self.store.video(video_id)
        target = resolve_video(video['root'], video['relative_path'])
        if not target.is_file():
            messagebox.showinfo('视频暂不可用', f'请接入“{video["source_name"]}”对应的硬盘。\n\n{target}\n\n若盘符改变，请编辑资料源根目录；若文件已移动，请使用“重新定位”。本机存档不受影响。', parent=owner)
            return
        if folder:
            subprocess.Popen(['explorer.exe', '/select,', str(target)])
        elif target.suffix.lower() in VIDEO_EXTENSIONS:
            if external:
                os.startfile(str(target))
                self.record_video_open(video['id'])
            else:
                from .player import Player
                try:
                    if self.player and self.player.winfo_exists():
                        self.player.load(video['id'], start_at=start_at)
                        self.player.lift()
                    else:
                        self.player = Player(self, video['id'], start_at=start_at)
                except RuntimeError as exc:
                    messagebox.showerror('播放器未能启动', f'{exc}\n可从“更多”使用系统默认播放器。', parent=owner)
        else:
            raise ValueError('只能打开支持的视频格式。')

    @guarded
    def record_milk_for_selected(self):
        self.flush_editor()
        ids = self.selected_ids()
        if len(ids) != 1:
            return
        self.record_milk_for_video(ids[0])

    @guarded
    def record_milk_for_video(self, video_id, *, position=0.0, parent=None):
        from .dialogs import MilkDialog
        video = self.store.video(video_id)
        counts = self.store.video_milk_counts(video_id)
        dlg = MilkDialog(parent or self.root, video['name'], position=position, counts=counts)
        if dlg.result is None:
            return False
        self.store.add_milk_log(video_id, position=position, note=dlg.result, recorded_at=dlg.recorded_at)
        updated = self.store.video_milk_counts(video_id)
        self.refresh_milk_views()
        self.notice(f'🥛 已记录「{video["name"]}」· 本年共 {updated["year"]} 杯')
        return True

    @guarded
    def open_video(self, folder=False, external=False):
        self.flush_editor()
        ids = self.selected_ids()
        if len(ids) != 1:
            return
        self.open_video_by_id(ids[0], folder=folder, external=external)

    @guarded
    def relink_video(self):
        self.flush_editor()
        ids = self.selected_ids()
        if len(ids) != 1:
            return
        video = self.store.video(ids[0])
        selected = filedialog.askopenfilename(parent=self.root, title='重新定位视频（必须位于此资料源根目录内）', filetypes=[('视频文件', ' '.join('*'+ext for ext in sorted(VIDEO_EXTENSIONS))), ('所有文件', '*.*')])
        if not selected:
            return
        target = Path(selected).resolve()
        base = Path(video['root']).resolve()
        if not target.is_relative_to(base):
            raise ValueError('该文件不在当前资料源根目录内。若盘符已改变，请先编辑资料源。')
        if target.suffix.lower() not in VIDEO_EXTENSIONS:
            raise ValueError('请选择支持的视频文件。')
        relative = normalize_relative(target.relative_to(base).as_posix())
        st = target.stat()
        same_file = (st.st_size == video['size'] and st.st_mtime == video['modified'])
        self.close_player()
        self.store.relink_video(ids[0], relative, preserve_fingerprint=same_file)
        self.refresh_all()

    @guarded
    def remove_videos(self):
        ids = self.selected_ids()
        if ids and messagebox.askyesno('移除视频存档', f'移除 {len(ids)} 条存档及其标签、备注和专题引用？\n原视频不会删除。下次扫描时可能重新收录。', parent=self.root):
            self.edit_id = None
            self.close_player()
            self.store.delete_videos(ids)
            self.refresh_all()

    @guarded
    def export_backup(self):
        self.flush_editor()
        from datetime import datetime
        path = filedialog.asksaveasfilename(parent=self.root, title='导出备份（请选择资料源以外的新文件）', defaultextension='.xueji', initialfile=f'学迹备份-{datetime.now():%Y%m%d-%H%M%S}.xueji', filetypes=[('学迹存档', '*.xueji')])
        if path:
            self.store.backup(path)
            self.notice(f'备份已导出：{path}')
            messagebox.showinfo('备份完成', f'目录、标签、备注、学习状态和专题已保存。\n备份不包含视频文件。\n\n{path}', parent=self.root)

    @guarded
    def restore_backup(self):
        self.flush_editor()
        path = filedialog.askopenfilename(parent=self.root, title='恢复资料库备份', filetypes=[('学迹存档', '*.xueji'), ('SQLite 数据库', '*.sqlite3')])
        if not path:
            return
        if messagebox.askyesno('恢复备份', '恢复会替换当前本机资料库。\n\n恢复前会自动保存当前资料库副本。原视频文件不会受到影响。\n\n是否继续？', parent=self.root):
            self.close_player()
            before = self.store.restore(path)
            self.edit_id = None
            self.scope = {}
            self.current_nav = 'all'
            self.refresh_all(clear_images=True)
            messagebox.showinfo('恢复完成', f'资料库已恢复。\n\n恢复前副本保存在：\n{before}', parent=self.root)

    def close_player(self):
        if self.player:
            self.player.close()

    def about(self):
        messagebox.showinfo('关于学迹', f'学迹 {__version__} · 本地学习资料库\n\n启动和浏览只读取本机存档，不扫描资料硬盘。\n手动更新才会访问资料目录；双击视频打开内置播放器，支持倍速与续播。\nCtrl / Shift 可多选；Ctrl+F 搜索；Ctrl+S 保存。\n标签支持选择或手动新增；喜欢的视频可在左侧集中查看。\n\n数据位置：\n{self.store.path}\n\n请定期通过“备份”菜单导出资料库。', parent=self.root)
