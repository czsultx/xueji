import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path
from .duplicates import candidates, duration_text


class DuplicateWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.title('视频查重')
        self.geometry('980x610')
        self.app = app
        self.db = app.store.db
        self.sid = app.scope.get('source_id')
        self.folder = app.scope.get('folder','')
        bar = ttk.Frame(self,padding=12)
        bar.pack(fill='x')
        self.scope = tk.StringVar(self,'当前文件夹' if self.sid is not None else '整个视频库')
        self.precision = tk.StringVar(self,'整秒')
        self.mode = tk.StringVar(self,'全部同长重复')
        for label,var,values in [('查找范围',self.scope,['当前文件夹','整个视频库'] if self.sid is not None else ['整个视频库']),
                                 ('查重模式',self.mode,['全部同长重复','仅异分辨率版本']),
                                 ('时长精度',self.precision,['整秒','毫秒'])]:
            ttk.Label(bar,text=label).pack(side='left',padx=5)
            choice=ttk.Combobox(bar,state='readonly',textvariable=var,values=values,width=13)
            choice.pack(side='left',padx=(0,12))
            choice.bind('<<ComboboxSelected>>',self.refresh)
        actions=ttk.Frame(self,padding=(12,0))
        actions.pack(fill='x')
        ttk.Label(actions,text='每组保留').pack(side='left',padx=5)
        self.keep_rule=tk.StringVar(self,'最高分辨率')
        rules=ttk.Combobox(actions,textvariable=self.keep_rule,state='readonly',width=14,
                           values=('最高分辨率','最小文件','最大文件'))
        rules.pack(side='left',padx=4)
        rules.bind('<<ComboboxSelected>>',lambda _: self.table.selection_set(()))
        ttk.Button(actions,text='选中其余版本',command=self.select_lower).pack(side='left',padx=4)
        ttk.Button(actions,text='清空选择',command=lambda:self.table.selection_set(())).pack(side='left',padx=4)
        self.delete_btn=ttk.Button(actions,text='删除所选…',command=self.review_selection,state='disabled')
        self.delete_btn.pack(side='right',padx=4)
        self.selection_text=tk.StringVar(self,value='已选 0 个')
        ttk.Label(actions,textvariable=self.selection_text).pack(side='right')
        self.summary=tk.StringVar(self)
        ttk.Label(self,textvariable=self.summary,padding=(16,5),wraplength=900).pack(anchor='w')
        frame=ttk.Frame(self,padding=10)
        frame.pack(fill='both',expand=True)
        self.table=ttk.Treeview(frame,columns=('duration','resolution','size'),show='tree headings')
        for col,title,width in [('#0','文件夹 / 视频文件',480),('duration','实际时长',115),('resolution','分辨率',110),('size','大小',90)]:
            self.table.heading(col,text=title)
            self.table.column(col,width=width,stretch=col=='#0')
        scroll=ttk.Scrollbar(frame,command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.table.pack(fill='both',expand=True)
        self.table.bind('<<TreeviewSelect>>',self.selection_changed)
        self.table.bind('<Double-1>',self.preview_video)
        self.table.bind('<Button-3>',self.context_menu)
        self.location = str(Path(app.store.source(self.sid)['root'])/self.folder) if self.sid is not None else ''
        self.refresh()

    def preview_video(self,event=None,video_id=None):
        if video_id is None:
            item = self.table.identify_row(event.y) if event is not None else (self.table.selection()[0] if self.table.selection() else '')
            if item not in self.items:
                return
            video_id = self.items[item].video_id
        from .paths import resolve_video
        video = self.app.store.video(video_id)
        target = resolve_video(video['root'], video['relative_path'])
        if not target.is_file():
            messagebox.showinfo('视频暂不可用', f'请接入“{video["source_name"]}”对应硬盘后再预览。\n\n{target}', parent=self)
            return
        from .player import Player
        try:
            if self.app.player and self.app.player.winfo_exists():
                self.app.player.load(video_id)
                self.app.player.lift()
            else:
                self.app.player = Player(self.app, video_id)
        except RuntimeError as exc:
            messagebox.showerror('播放器未能启动', str(exc), parent=self)

    def open_folder(self,video_id):
        import subprocess
        from .paths import resolve_video
        video = self.app.store.video(video_id)
        target = resolve_video(video['root'], video['relative_path'])
        if not target.is_file():
            messagebox.showinfo('视频暂不可用', f'请接入“{video["source_name"]}”对应硬盘。\n\n{target}', parent=self)
            return
        subprocess.Popen(['explorer.exe', '/select,', str(target)])

    def context_menu(self,event):
        item = self.table.identify_row(event.y)
        if item not in self.items:
            return
        if item not in self.table.selection():
            self.table.selection_set(item)
        vid = self.items[item].video_id
        menu = tk.Menu(self, tearoff=False)
        menu.add_command(label='播放视频预览', command=lambda: self.preview_video(video_id=vid))
        menu.add_command(label='打开所在文件夹', command=lambda: self.open_folder(vid))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            menu.after_idle(menu.destroy)

    def refresh(self,event=None):
        local=self.scope.get()=='当前文件夹'
        exact=self.precision.get()=='毫秒'
        same_res=self.mode.get()=='全部同长重复'
        matches=candidates(self.db,'milliseconds' if exact else 'seconds',self.sid if local else None,self.folder,same_resolution=same_res)
        self.table.delete(*self.table.get_children())
        self.items={}
        self.groups=[rows for _,rows in matches]
        for key,rows in matches:
            time=duration_text(key[-1]) if exact else duration_text(key[-1]*1000).split('.')[0]
            group=self.table.insert('','end',text=f'{rows[0][0].parent}  ·  {time}',open=True)
            for row in rows:
                path,size,width,height,ms,vid,_ = row
                iid=str(vid)
                self.items[iid]=row
                self.table.insert(group,'end',iid=iid,text=path.name,values=(duration_text(ms),f'{width} × {height}',f'{size/1024**2:,.1f} MiB'))
        location=self.location if local else '整个视频库（各文件夹分别比较）'
        missing_info = self.app.store.missing_media_info_count(self.sid if local else None, self.folder)
        hint = f'　·　另有 {missing_info} 个视频缺少时长/分辨率缓存（可手动更新目录补齐）' if missing_info else ''
        self.summary.set(f'{location}　·　{len(matches)} 组，{sum(len(rows) for _,rows in matches)} 个候选视频（双击可播放对比）{hint}')

        self.selection_changed()

    def selection_changed(self,event=None):
        selected=[self.items[i] for i in self.table.selection() if i in self.items]
        count=len(selected)
        mib=sum(row.size for row in selected)/1024**2
        self.selection_text.set(f'已选 {count} 个 · 共 {mib:,.1f} MiB')
        self.delete_btn.configure(state='normal' if count else 'disabled')

    def select_lower(self):
        selected=[]
        rule=self.keep_rule.get()
        for rows in self.groups:
            if len(rows) <= 1:
                continue
            if rule == '最高分辨率':
                ordered = sorted(rows, key=lambda r: (-r.width*r.height, -r.size, len(r.path.name), r.path.name.casefold(), r.video_id))
            elif rule == '最小文件':
                ordered = sorted(rows, key=lambda r: (r.size, -r.width*r.height, len(r.path.name), r.path.name.casefold(), r.video_id))
            else:
                ordered = sorted(rows, key=lambda r: (-r.size, -r.width*r.height, len(r.path.name), r.path.name.casefold(), r.video_id))
            selected.extend(str(r.video_id) for r in ordered[1:])
        self.table.selection_set(selected)
        self.selection_changed()

    def review_selection(self):
        rows=[self.items[i] for i in self.table.selection() if i in self.items]
        review_removal(self.app,self,rows,self.refresh)


def review_removal(app,parent,rows,refresh=None):
    if not rows:
        return
    dialog=tk.Toplevel(parent)
    dialog.title('确认处理所选视频')
    dialog.geometry('780x400')
    dialog.transient(parent)
    box=ttk.Frame(dialog,padding=14)
    box.pack(fill='both',expand=True)
    ttk.Label(box,text=f'已选 {len(rows)} 个视频。请核对完整路径；移除存档会同时移除对应标签和备注。',wraplength=720).pack(anchor='w')
    listing=tk.Text(box,wrap='word',height=12)
    listing.pack(fill='both',expand=True,pady=10)
    listing.insert('1.0','\n'.join(f'{row.path}  [{row.width or "?"} × {row.height or "?"}，{row.size/1024**2:,.1f} MiB]' for row in rows))
    listing.configure(state='disabled')
    buttons=ttk.Frame(box)
    buttons.pack(fill='x')
    def confirm(recycle):
        dialog.destroy()
        remove_selected(app,parent,rows,recycle,refresh)
    ttk.Button(buttons,text='取消',command=dialog.destroy).pack(side='left')
    ttk.Button(buttons,text='仅移除学迹存档',command=lambda:confirm(False)).pack(side='right')
    ttk.Button(buttons,text='原文件移入回收站并移除存档',command=lambda:confirm(True)).pack(side='right',padx=6)
    dialog.bind('<Escape>',lambda _:dialog.destroy())
    dialog.grab_set()



def remove_selected(app,parent,rows,recycle,refresh):
    from .recycle import remove_candidate
    app.flush_editor()
    player=app.player
    if player and player.winfo_exists() and player.current and any(r.video_id==player.current['id'] for r in rows):
        app.close_player()
    errors=[]
    for row in rows:
        try:
            remove_candidate(app.store,row,recycle)
        except Exception as exc:
            errors.append(f'{row.path}：{exc}')
    app.refresh_all()
    if refresh:
        refresh()
    message=f'已处理 {len(rows)-len(errors)} 个视频。'
    if errors:
        messagebox.showwarning('部分项目未完成',message+'\n'+'\n'.join(errors[:8]),parent=parent)
    else:
        messagebox.showinfo('处理完成',message,parent=parent)
