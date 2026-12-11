"""Left navigation tree controller: sources, folders, favorites, topics, tags, and lazy covers."""
from pathlib import PurePosixPath
import tkinter as tk
from tkinter import ttk, messagebox

from .favorites import favorite_nodes


class NavUI:
    def build_nav(self, parent):
        title = ttk.Frame(parent)
        title.pack(fill='x', pady=(0, 12))
        ttk.Label(title, text='我的资料库', style='Heading.TLabel').pack(side='left')
        ttk.Button(title, text='＋ 专题', command=self.new_collection, width=7).pack(side='right')
        frame = ttk.Frame(parent)
        frame.pack(fill='both', expand=True)
        self.nav = ttk.Treeview(frame, show='tree', selectmode='browse', style='Nav.Treeview')
        self.nav.column('#0', width=205, minwidth=150)
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.nav.yview)
        self.nav_covers = {}
        self.nav_images = {}
        self.nav_image_job = None

        def scrolled(first, last):
            scroll.set(first, last)
            self.schedule_nav_images()

        self.nav.configure(yscrollcommand=scrolled)
        self.nav.bind('<Destroy>', self.cancel_nav_images)
        self.nav.bind('<<TreeviewOpen>>', lambda _: self.schedule_nav_images())
        self.nav.bind('<Configure>', lambda _: self.schedule_nav_images())
        scroll.pack(side='right', fill='y')
        self.nav.pack(side='left', fill='both', expand=True)
        self.nav.bind('<<TreeviewSelect>>', self.on_nav)
        self.nav_menu = tk.Menu(self.nav, tearoff=False)
        self.nav.bind('<Button-3>', self.nav_folder_menu)
        ttk.Label(parent, text='目录来自本机存档\n硬盘未连接，也能安心整理', style='Muted.TLabel', padding=(4, 12)).pack(
            side='bottom', anchor='w', before=frame
        )

    def cancel_nav_images(self, event):
        if event.widget == self.nav and self.nav_image_job is not None:
            self.root.after_cancel(self.nav_image_job)
            self.nav_image_job = None

    def schedule_nav_images(self):
        if self.nav_image_job is None:
            self.nav_image_job = self.root.after_idle(self.paint_nav_images)

    def paint_nav_images(self):
        self.nav_image_job = None
        if not self.nav.winfo_exists():
            return
        visible = {self.nav.identify_row(y) for y in range(0, self.nav.winfo_height(), 12)}
        for item in self.nav_images.keys() - visible:
            if self.nav.exists(item):
                self.nav.item(item, image='')
            del self.nav_images[item]
        for item in visible - self.nav_images.keys():
            scope, _ = self.nav_map.get(item, ({}, ''))
            vid = self.nav_covers.get((scope.get('source_id'), scope.get('folder', '').casefold()))
            if vid:
                preview = self.cached_variant(vid, 5)
                if preview:
                    self.nav_images[item] = preview
                    self.nav.item(item, image=preview)

    def refresh_nav(self, *, counts=None, sources=None, collections=None):
        self.nav_covers = self.store.navigation_covers()
        self.nav_images.clear()
        self.schedule_nav_images()
        self.folder_meta = self.store.folder_metadata()
        counts = counts if counts is not None else self.store.counts()
        sources = sources if sources is not None else self.store.sources()
        collections = collections if collections is not None else self.store.collections()

        opened = {item for item in self.nav_map if self.nav.exists(item) and self.nav.item(item, 'open')}
        for group in ('sources', 'collections', 'tags'):
            if self.nav.exists(group) and self.nav.item(group, 'open'):
                opened.add(group)
        children = self.nav.get_children()
        if children:
            self.nav.delete(*children)
        self.nav_map = {
            'all': ({}, '全部视频'),
            'favorites': ({'favorite': True}, '我喜欢的'),
            'milk': ({'milk': True}, '🥛 牛奶记录'),
        }
        self.nav.insert('', 'end', iid='all', text='  全部视频')
        fav_total = counts['favorites'] + sum(bool(m.get('favorite')) for m in self.folder_meta.values())
        self.nav.insert('', 'end', iid='favorites', text=f'  ♥ 我喜欢的  ·  {fav_total}')
        self.favorite_nodes = favorite_nodes(self.store.videos(favorite=True))
        self.nav.item('favorites', open='favorites' in opened or self.current_nav.startswith('fav'))
        for key, node in self.favorite_nodes.items():
            self.nav.insert(node['parent'], 'end', iid=key, text=f'{node["name"]}  ·  {node["video_count"]}', open=key in opened)
            self.nav_map[key] = (node['scope'], node['name'])
        self.nav.insert('', 'end', iid='milk', text=f'  🥛 牛奶记录  ·  {counts.get("milk_year", 0)}')
        self.nav.insert('', 'end', iid='sources', text='资料源', open=True)
        for source in sources:
            sid = source['id']
            item = f'source:{sid}'
            self.nav.insert('sources', 'end', iid=item, text=f'{source["name"]}  ·  {source["count"]}', open=item in opened)
            self.nav_map[item] = ({'source_id': sid}, source['name'])
            parents = set()
            for folder in self.store.folders(sid):
                key = f'folder:{sid}:{folder}'
                parent_path = str(PurePosixPath(folder).parent)
                parent_key = item if parent_path == '.' else f'folder:{sid}:{parent_path}'
                parents.add(parent_key)
                liked = self.folder_meta.get((sid, folder.casefold()), {}).get('favorite')
                label = (f'♥{liked} ' if liked else '') + PurePosixPath(folder).name
                self.nav.insert(parent_key, 'end', iid=key, text=label, open=key in opened)
                self.nav_map[key] = ({'source_id': sid, 'folder': folder}, PurePosixPath(folder).name)

            def priority(key, _sid=sid):
                path = self.nav_map[key][0]['folder']
                meta = self.folder_meta.get((_sid, path.casefold()), {})
                return not meta.get('pinned'), -meta.get('favorite', 0)

            for parent in parents:
                kids = sorted(self.nav.get_children(parent), key=priority)
                self.nav.set_children(parent, *kids)
        self.nav.insert('', 'end', iid='collections', text='课程 / 专题', open=True)
        for topic in collections:
            item = f'collection:{topic["id"]}'
            self.nav.insert('collections', 'end', iid=item, text=f'{topic["name"]}  ·  {topic["count"]}')
            self.nav_map[item] = ({'collection_id': topic['id']}, topic['name'])
        self.nav.insert('', 'end', iid='tags', text='标签', open=True)
        sid = self.scope.get('source_id')
        self.refresh_tag_nav(sid if f'source:{sid}' in self.nav_map else None)
        if self.current_nav not in self.nav_map:
            source_key = f'source:{self.scope.get("source_id")}'
            self.current_nav = 'favorites' if self.scope.get('favorite') else (source_key if source_key in self.nav_map else 'all')
            self.scope = self.nav_map[self.current_nav][0]
            self.refresh_tag_nav(self.scope.get('source_id'))
        self.nav.selection_set(self.current_nav)
        self.nav.focus(self.current_nav)
        self.title_var.set(self.nav_map[self.current_nav][1])

    def refresh_nav_milk_badge(self, counts=None):
        if self.nav.exists('milk'):
            counts = counts if counts is not None else self.store.counts()
            self.nav.item('milk', text=f'  🥛 牛奶记录  ·  {counts.get("milk_year", 0)}')

    def refresh_tag_nav(self, sid):
        for child in self.nav.get_children('tags'):
            self.nav_map.pop(child, None)
            self.nav.delete(child)
        name = self.nav_map[f'source:{sid}'][1] if sid is not None else '全部视频'
        self.nav.item('tags', text=f'标签 · {name}')
        for tag, count in self.store.tags(sid):
            key = 'tag:' + tag
            self.nav.insert('tags', 'end', iid=key, text=f'# {tag}  ·  {count}')
            scope = {'tag': tag}
            if sid is not None:
                scope['source_id'] = sid
            self.nav_map[key] = (scope, f'# {tag}')

    def on_nav(self, _=None):
        items = self.nav.selection()
        if not items or items[0] == self.current_nav or items[0] not in self.nav_map:
            return
        try:
            self.flush_editor()
        except Exception as exc:
            messagebox.showerror('修改未保存', str(exc), parent=self.root)
            self.nav.selection_set(self.current_nav)
            return
        destination = items[0]
        previous = self.current_nav
        if destination in self.folder_rows:
            view = self.gallery.canvas if self.gallery_mode else self.video_tree
            self.folder_positions[previous] = (destination, self.gallery_mode, view.yview()[0])
        saved = self.folder_positions.get(destination)
        previous_sid = self.scope.get('source_id')
        self.current_nav = items[0]
        self.scope, title = self.nav_map[items[0]]
        if destination == 'milk':
            self.title_var.set(title)
            self.show_center_view(milk=True)
            return
        self.show_center_view(milk=False)
        if self.scope.get('source_id') != previous_sid:
            self.refresh_tag_nav(self.scope.get('source_id'))
        if self.scope.get('folder'):
            sid, path = self.scope['source_id'], self.scope['folder']
            self.store.record_folder_open(sid, path)
            meta = self.folder_meta.setdefault((sid, path.casefold()), {})
            meta['opens'] = meta.get('opens', 0) + 1
        self.title_var.set(title)
        self.refresh_videos()
        if saved and saved[0] == previous and self.video_tree.exists(previous):
            self.video_tree.selection_set(previous)
            self.video_tree.focus(previous)
            self.display_selection()
            if self.gallery_mode:
                self.gallery.pending_fraction = saved[2] if saved[1] else None
                self.gallery.pending_item = previous
                self.gallery.schedule()
            else:
                if saved[1]:
                    self.video_tree.see(previous)
                else:
                    self.root.after_idle(
                        lambda: self.video_tree.yview_moveto(saved[2]) if self.current_nav == destination else None
                    )

    def navigate(self, item):
        if self.nav.exists(item):
            self.nav.selection_set(item)
            self.nav.see(item)
            self.on_nav()

    def go_parent(self):
        sid, folder = self.scope.get('source_id'), self.scope.get('folder')
        if self.scope.get('favorite'):
            if self.current_nav in self.favorite_nodes:
                self.navigate(self.favorite_nodes[self.current_nav]['parent'])
            return
        if sid is None or not folder:
            return
        parent = str(PurePosixPath(folder).parent)
        self.navigate(f'source:{sid}' if parent == '.' else f'folder:{sid}:{parent}')

    def nav_folder_menu(self, event):
        item = self.nav.identify_row(event.y)
        scope, _ = self.nav_map.get(item, ({}, ''))
        sid = scope.get('source_id')
        folder = scope.get('folder')
        if sid is None:
            return

        self.nav_menu.delete(0, 'end')
        if not folder:
            self.nav_menu.add_command(label='发现并扫描新增文件夹…', command=lambda s=sid: self.discover_and_scan_folders(s))
            self.nav_menu.add_command(label='仅扫描指定文件夹…', command=lambda s=sid: self.pick_and_scan_folder(s))
            self.nav_menu.add_command(label='全量更新目录', command=lambda s=sid: self.scan_source(s))
            self.nav_menu.add_separator()
            self.nav_menu.add_command(label='移动资料源…', command=lambda s=sid: self.move_source(s))
            self.nav_menu.add_command(label='编辑资料源…', command=lambda s=sid, it=item: (self.navigate(it), self.edit_source()))
        else:
            liked = self.folder_meta.get((sid, folder.casefold()), {}).get('favorite', False)

            def apply(add):
                self.flush_editor()
                if add:
                    self.store.add_like(folders=[(sid, folder)])
                else:
                    self.store.mark_folders([(sid, folder)], 'favorite', False)
                self.refresh_all()

            self.nav_menu.add_command(label='仅扫描此文件夹', command=lambda s=sid, f=folder: self.scan_folders(s, [f]))
            self.nav_menu.add_command(label='发现新增子文件夹…', command=lambda s=sid, f=folder: self.discover_and_scan_folders(s, f))
            self.nav_menu.add_separator()
            self.nav_menu.add_command(label='喜欢 +1', command=lambda: apply(True))
            self.add_like_count_menu(self.nav_menu, folder=(sid, folder))
            if liked:
                self.nav_menu.add_command(label='不喜欢（清零）', command=lambda: apply(False))
        try:
            self.nav_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.nav_menu.grab_release()
        return 'break'
