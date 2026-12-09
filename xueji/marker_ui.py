"""Timestamp markers, independent of video notes and tags."""
import sqlite3
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox


from .formatting import timestamp_text as timestamp


class MarkerPanel(ttk.Frame):
    def __init__(self, notebook, player):
        super().__init__(notebook, padding=10, style='Player.Panel.TFrame')
        self.player = player
        self.rows = []
        self.title_var = tk.StringVar()
        ttk.Label(self, text='记下当前时刻，单击选中改名/删除，双击跳转', style='Player.Muted.TLabel').pack(anchor='w', pady=(0, 8))
        ttk.Entry(self, textvariable=self.title_var, width=27, style='Player.TEntry').pack(fill='x')
        ttk.Button(self, text='＋ 标记当前时刻', style='Player.Primary.TButton', command=self.add).pack(fill='x', pady=(8, 10))
        listing_frame = ttk.Frame(self, style='Player.Panel.TFrame')
        self.listing = ttk.Treeview(
            listing_frame, columns=('time', 'title'), show='headings',
            selectmode='browse', height=5, style='Player.Treeview',
        )
        self.listing.heading('time', text='时间')
        self.listing.heading('title', text='名称')
        self.listing.column('time', width=72, stretch=False)
        self.listing.column('title', width=155)
        scroll = ttk.Scrollbar(listing_frame, orient='vertical', command=self.listing.yview, style='Player.Vertical.TScrollbar')
        self.listing.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.listing.pack(fill='both', expand=True)
        self.listing.bind('<ButtonRelease-1>', self.clicked)
        self.listing.bind('<Double-1>', self.jump)
        self.listing.bind('<Return>', self.jump)
        footer = ttk.Frame(self, style='Player.Panel.TFrame')
        footer.pack(side='bottom', fill='x')
        buttons = ttk.Frame(footer, style='Player.Panel.TFrame')
        buttons.pack(fill='x', pady=10)
        ttk.Button(buttons, text='改名', command=self.rename, width=6, style='Player.TButton').pack(side='left')
        ttk.Button(buttons, text='删除', command=self.remove, width=6, style='Player.TButton').pack(side='left', padx=6)
        ttk.Button(buttons, text='跳转', command=self.jump, width=6, style='Player.TButton').pack(side='right')
        ttk.Button(footer, text='查看独立配置文件', command=self.show_config, style='Player.TButton').pack(fill='x')
        ttk.Label(footer, text='配置由学迹维护，随资料库备份\n仅存本机，不修改原视频', style='Player.Muted.TLabel').pack(anchor='w', pady=(8, 0))
        listing_frame.pack(fill='both', expand=True)

    def refresh(self, sync=False):
        if not self.player.current:
            self.rows = []
            self.listing.delete(*self.listing.get_children())
            return
        self.rows = self.player.app.store.markers(self.player.current['id'])
        self.listing.delete(*self.listing.get_children())
        for i, marker in enumerate(self.rows):
            self.listing.insert('', 'end',iid=str(i),values=(timestamp(marker['time']),marker['title']))
        self.title_var.set('')
        if sync:
            try:
                self.player.app.store.marker_config_path(self.player.current['id'])
            except (ValueError,OSError,sqlite3.Error):
                self.player.status.set('标记可用，独立配置同步失败；可点“查看配置”重试')
        if hasattr(self.player, 'sync_seek_markers'):
            self.player.sync_seek_markers()

    def selected(self):
        items = self.listing.selection()
        return int(items[0]) if items else None

    def persist(self, rows):
        if not self.player.current:
            return
        try:
            self.player.app.store.save_markers(self.player.current['id'],rows)
            self.refresh()
            self.player.status.set('片段标记已保存到本机配置')
            if hasattr(self.player.app, 'notify_change'):
                self.player.app.notify_change('markers', self.player.current['id'])
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.refresh()
            messagebox.showerror('标记保存提示',str(exc),parent=self.player)

    def add(self):
        if not self.player.ready or not self.player.current:
            self.player.status.set('视频加载完成后可添加标记')
            return
        value = max(0,self.player.position)
        title = self.title_var.get().strip() or '标记 '+timestamp(value)
        self.persist(self.rows+[{'time':value,'title':title}])

    def rename(self):
        index = self.selected()
        if index is None or not self.player.current:
            return
        title = self.title_var.get().strip()
        if not title:
            self.player.status.set('请在上方输入标记名称')
            return
        rows = [dict(row) for row in self.rows]
        rows[index]['title'] = title
        self.persist(rows)

    def remove(self):
        index = self.selected()
        if index is not None and self.player.current:
            self.persist([row for i,row in enumerate(self.rows) if i!=index])

    def clicked(self,event):
        item = self.listing.identify_row(event.y)
        if item:
            self.listing.selection_set(item)
            self.title_var.set(self.rows[int(item)]['title'])

    def jump(self,_=None):
        index = self.selected()
        if index is not None and self.player.ready:
            marker = self.rows[index]
            if self.player.duration and marker['time']>=self.player.duration:
                self.player.status.set('标记时间超出当前视频长度')
                return 'break'
            self.player.send('seek',marker['time'],'absolute+exact')
            self.player.send('set','pause','no')
            self.player.status.set('跳转到 '+timestamp(marker['time']))
        return 'break'

    def show_config(self):
        if not self.player.current:
            return
        try:
            store = self.player.app.store
            path = store.marker_config_path(self.player.current['id'])
            if path is None:
                path = store.save_markers(self.player.current['id'],[])
            subprocess.Popen(['explorer','/select,',str(path)])
        except (ValueError,OSError,sqlite3.Error) as exc:
            messagebox.showerror('配置文件提示',str(exc),parent=self.player)
