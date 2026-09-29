"""Timestamp markers, independent of video notes and tags."""
import sqlite3
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox


def timestamp(value):
    total = max(0,int(value))
    hours, rest = divmod(total,3600)
    minutes, seconds = divmod(rest,60)
    return f'{hours:02}:{minutes:02}:{seconds:02}'


class MarkerPanel(ttk.Frame):
    def __init__(self, notebook, player):
        super().__init__(notebook,padding=8)
        self.player = player
        self.rows = []
        self.title_var = tk.StringVar()
        ttk.Label(self,text='记下当前时刻，点击标记即可跳转',style='Muted.TLabel').pack(anchor='w',pady=(0,10))
        ttk.Entry(self,textvariable=self.title_var,width=27).pack(fill='x')
        ttk.Button(self,text='＋ 标记当前时刻',style='Primary.TButton',command=self.add).pack(fill='x',pady=(8,12))
        listing_frame = ttk.Frame(self)
        self.listing = ttk.Treeview(listing_frame,columns=('time','title'),show='headings',selectmode='browse',height=5)
        self.listing.heading('time',text='时间')
        self.listing.heading('title',text='名称')
        self.listing.column('time',width=75,stretch=False)
        self.listing.column('title',width=155)
        scroll = ttk.Scrollbar(listing_frame,orient='vertical',command=self.listing.yview)
        self.listing.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.listing.pack(fill='both',expand=True)
        self.listing.bind('<ButtonRelease-1>',self.clicked)
        self.listing.bind('<Return>',self.jump)
        footer = ttk.Frame(self)
        footer.pack(side='bottom',fill='x')
        buttons = ttk.Frame(footer)
        buttons.pack(fill='x',pady=10)
        ttk.Button(buttons,text='改名',command=self.rename,width=6).pack(side='left')
        ttk.Button(buttons,text='删除',command=self.remove,width=6).pack(side='left',padx=6)
        ttk.Button(buttons,text='跳转',command=self.jump,width=6).pack(side='right')
        ttk.Button(footer,text='查看独立配置文件',command=self.show_config).pack(fill='x')
        ttk.Label(footer,text='配置由学迹维护，随资料库备份\n仅存本机，不修改原视频',style='Muted.TLabel').pack(anchor='w',pady=(10,0))
        listing_frame.pack(fill='both',expand=True)

    def refresh(self, sync=False):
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

    def selected(self):
        items = self.listing.selection()
        return int(items[0]) if items else None

    def persist(self, rows):
        try:
            self.player.app.store.save_markers(self.player.current['id'],rows)
            self.refresh()
            self.player.status.set('片段标记已保存到本机配置')
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.refresh()
            messagebox.showerror('标记保存提示',str(exc),parent=self.player)

    def add(self):
        if not self.player.ready:
            self.player.status.set('视频加载完成后可添加标记')
            return
        value = max(0,self.player.position)
        title = self.title_var.get().strip() or '标记 '+timestamp(value)
        self.persist(self.rows+[{'time':value,'title':title}])

    def rename(self):
        index = self.selected()
        if index is None:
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
        if index is not None:
            self.persist([row for i,row in enumerate(self.rows) if i!=index])

    def clicked(self,event):
        item = self.listing.identify_row(event.y)
        if item:
            self.listing.selection_set(item)
            self.title_var.set(self.rows[int(item)]['title'])
            self.jump()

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
        try:
            store = self.player.app.store
            path = store.marker_config_path(self.player.current['id'])
            if path is None:
                path = store.save_markers(self.player.current['id'],[])
            subprocess.Popen(['explorer','/select,',str(path)])
        except (ValueError,OSError,sqlite3.Error) as exc:
            messagebox.showerror('配置文件提示',str(exc),parent=self.player)
