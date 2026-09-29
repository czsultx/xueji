"""Learning playback window. Metadata is stored locally; media stays read-only."""
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from .mpv_engine import MPV
from .paths import resolve_video
from .dialogs import NotesDialog
from .marker_ui import MarkerPanel


def clock_text(seconds):
    seconds=max(0,int(seconds or 0))
    hours,rest=divmod(seconds,3600)
    minutes,seconds=divmod(rest,60)
    return f'{hours}:{minutes:02}:{seconds:02}' if hours else f'{minutes:02}:{seconds:02}'


class Player(tk.Toplevel):
    def __init__(self,app,video_id):
        super().__init__(app.root)
        self.app=app
        self.engine=None
        self.current=None
        self.ready=False
        self.loading=False
        self.closed=False
        self.dragging=False
        self.full=False
        self.job=None
        self.last_save=time.monotonic()
        self.position=0
        self.duration=0
        self.playlist=[]
        self.title('学迹 · 学习播放')
        self.geometry('1160x740')
        self.minsize(960,600)
        self.configure(bg='#F5F7FB')
        self.protocol('WM_DELETE_WINDOW',self.close)
        try:
            self.build()
            self.update_idletasks()
            self.engine=MPV(self.surface.winfo_id())
            self.bind('<F11>',lambda _:self.toggle_fullscreen())
            self.bind('<Escape>',lambda _:self.toggle_fullscreen() if self.full else None)
            self.bind('<space>',self.space)
            self.bind('<Left>',lambda event:self.seek_key(event,-5))
            self.bind('<Right>',lambda event:self.seek_key(event,5))
            self.load(video_id)
            self.job=self.after(100,self.tick)
        except Exception:
            if self.engine:
                self.engine.close()
            self.destroy()
            raise

    def build(self):
        self.header=ttk.Frame(self,padding=(20,14))
        self.header.pack(fill='x')
        self.name=tk.StringVar(value='正在打开视频…')
        ttk.Label(self.header,textvariable=self.name,font=('Microsoft YaHei UI',14,'bold'),wraplength=850).pack(side='left')
        ttk.Button(self.header,text='全屏 F11',command=self.toggle_fullscreen).pack(side='right')
        self.body=ttk.Panedwindow(self,orient='horizontal')
        self.body.pack(fill='both',expand=True,padx=18,pady=(0,16))
        left=ttk.Frame(self.body)
        self.side=ttk.Frame(self.body,width=280,padding=(16,0,0,0))
        self.body.add(left,weight=1)
        self.body.add(self.side,weight=0)
        self.surface=tk.Frame(left,bg='#10131B',width=760,height=420,takefocus=True)
        self.surface.pack(fill='both',expand=True)
        self.surface.bind('<Double-1>',lambda _:self.toggle_fullscreen())
        progress=ttk.Frame(left,padding=(4,10,4,0))
        progress.pack(fill='x')
        self.progress=tk.DoubleVar(value=0)
        self.seek=ttk.Scale(progress,from_=0,to=1,variable=self.progress)
        self.seek.pack(fill='x')
        self.seek.bind('<ButtonPress-1>',lambda _:setattr(self,'dragging',True))
        self.seek.bind('<ButtonRelease-1>',self.seek_release)
        self.seek.bind('<KeyRelease>',self.seek_release)
        timing=ttk.Frame(left,padding=(4,2,4,8))
        timing.pack(fill='x')
        self.time_var=tk.StringVar(value='0:00 / 0:00')
        self.status=tk.StringVar(value='准备播放')
        ttk.Label(timing,textvariable=self.time_var,style='Muted.TLabel').pack(side='left')
        ttk.Label(timing,textvariable=self.status,style='Muted.TLabel').pack(side='right')
        controls=ttk.Frame(left,padding=(0,0,0,8))
        controls.pack(fill='x')
        self.prev=ttk.Button(controls,text='上一集',width=6,command=lambda:self.adjacent(-1))
        self.prev.pack(side='left')
        self.pause=ttk.Button(controls,text='暂停',width=6,style='Primary.TButton',command=self.toggle_pause)
        self.pause.pack(side='left',padx=6)
        self.next=ttk.Button(controls,text='下一集',width=6,command=lambda:self.adjacent(1))
        self.next.pack(side='left')
        ttk.Button(controls,text='字幕…',width=6,command=self.subtitle).pack(side='right')
        self.speed=tk.StringVar(value='1.0')
        speed=ttk.Combobox(controls,textvariable=self.speed,values=['0.5','0.75','1.0','1.25','1.5','1.75','2.0','3.0'],state='readonly',width=5)
        speed.pack(side='right',padx=8)
        speed.bind('<<ComboboxSelected>>',lambda _:self.send('set','speed',self.speed.get()))
        ttk.Label(controls,text='倍速').pack(side='right')
        audio=ttk.Frame(left)
        audio.pack(fill='x')
        ttk.Label(audio,text='音量',style='Muted.TLabel').pack(side='left')
        self.volume=tk.DoubleVar(value=70)
        ttk.Scale(audio,from_=0,to=100,variable=self.volume,length=150,
                  command=lambda value:self.send('set','volume',float(value))).pack(side='left',padx=8)
        ttk.Label(audio,text='空格暂停 · ← → 跳转5秒',style='Muted.TLabel').pack(side='right')
        notebook=ttk.Notebook(self.side)
        notebook.pack(fill='both',expand=True)
        listing=ttk.Frame(notebook,padding=8)
        notes=ttk.Frame(notebook,padding=8)
        notebook.add(listing,text='当前文件夹')
        notebook.add(notes,text='独立备注')
        self.markers_panel=MarkerPanel(notebook,self)
        notebook.add(self.markers_panel,text='片段标记')
        self.path_var=tk.StringVar()
        ttk.Label(listing,textvariable=self.path_var,wraplength=245,style='Muted.TLabel').pack(anchor='w',pady=(0,12))
        self.listbox=tk.Listbox(listing,width=29,relief='flat',borderwidth=0,highlightthickness=0,
                               background='white',selectbackground='#E7EBFB',selectforeground='#5367C4',exportselection=False)
        scroll=ttk.Scrollbar(listing,command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.listbox.pack(fill='both',expand=True)
        self.listbox.bind('<Double-1>',self.play_selected)
        self.listbox.bind('<Return>',self.play_selected)
        ttk.Label(notes,text='备注与标签分开保存',style='Muted.TLabel').pack(anchor='w',pady=(0,10))
        self.note_text=tk.Text(notes,width=27,height=10,wrap='word',relief='flat',padx=10,pady=10,state='disabled')
        self.note_text.pack(fill='both',expand=True)
        ttk.Button(notes,text='编辑本视频备注',command=self.edit_note).pack(fill='x',pady=(12,0))

    def send(self,*args):
        if self.engine and not self.closed:
            try:
                self.engine.command(*args)
            except RuntimeError as exc:
                self.status.set(str(exc))

    def load(self,video_id):
        if self.loading:
            self.status.set('正在加载，请稍候…')
            return
        video=self.app.store.video(video_id)
        path=resolve_video(video['root'],video['relative_path'])
        if not path.is_file():
            messagebox.showinfo('视频暂不可用','请接入对应硬盘，或在资料库中重新定位文件。',parent=self)
            return
        self.save_progress()
        self.current=video
        self.ready=False
        self.loading=True
        self.position=self.duration=0
        self.name.set(video['name'])
        self.title(video['name']+' · 学迹')
        self.status.set('正在加载…')
        folder=video['relative_path'].rpartition('/')[0]
        self.path_var.set(video['source_name']+' / '+(folder or '根目录'))
        self.playlist=self.app.store.videos(source_id=video['source_id'],folder=folder or None,recursive=False)
        self.listbox.delete(0,'end')
        selected=0
        for index,row in enumerate(self.playlist):
            self.listbox.insert('end',('△ ' if row['missing'] else '')+row['name'])
            if row['id']==video_id:
                selected=index
        self.listbox.selection_set(selected)
        self.listbox.see(selected)
        self.prev.configure(state='normal' if selected else 'disabled')
        self.next.configure(state='normal' if selected<len(self.playlist)-1 else 'disabled')
        self.show_note()
        self.markers_panel.refresh(sync=True)
        progress=self.app.store.playback(video_id)
        start=progress['position'] if progress else 0
        if progress and progress['duration'] and start >= progress['duration']-3:
            start=0
        self.resume_start=start
        self.engine.load(path,start)

    def show_note(self):
        self.note_text.configure(state='normal')
        self.note_text.delete('1.0','end')
        self.note_text.insert('1.0',self.app.store.video(self.current['id'])['notes'])
        self.note_text.configure(state='disabled')

    def edit_note(self):
        if not self.current:
            return
        self.app.flush_editor()
        video=self.app.store.video(self.current['id'])
        value=NotesDialog(self,video['name'],initial=video['notes']).result
        if value is not None:
            self.app.flush_editor()
            self.app.store.set_notes(video['id'],value)
            self.app.refresh_videos()
            self.show_note()

    def tick(self):
        if self.closed:
            return
        for kind,value in self.engine.poll():
            if kind=='loaded':
                self.ready=True
                self.loading=False
                self.position=self.resume_start
                self.send('set','pause','no')
                self.status.set('已继续上次进度' if self.resume_start else '正在播放')
            elif kind=='error':
                self.status.set('播放失败：'+str(value))
                self.loading=False
                self.ready=False
            elif kind=='warning':
                self.status.set('操作未完成：'+str(value))
        values=self.engine.values
        if self.ready:
            self.position=values.get('time-pos',self.position)
            self.duration=values.get('duration',self.duration)
            self.seek.configure(to=max(1,self.duration))
            if not self.dragging:
                self.progress.set(self.position)
            self.time_var.set(clock_text(self.position)+' / '+clock_text(self.duration))
            self.pause.configure(text='播放' if values.get('pause') else '暂停')
            if values.get('eof-reached'):
                self.status.set('播放完毕 · 可切换下一集')
                self.position=self.duration
            if time.monotonic()-self.last_save>=5:
                self.save_progress()
        self.job=self.after(150,self.tick)

    def save_progress(self):
        if self.current and self.ready and self.duration>0:
            self.app.store.save_playback(self.current,self.position,self.duration)
        self.last_save=time.monotonic()

    def toggle_pause(self):
        if self.engine.values.get('eof-reached'):
            self.send('seek',0,'absolute+exact')
            self.send('set','pause','no')
        else:
            self.send('cycle','pause')

    def space(self,event):
        if isinstance(event.widget,(tk.Text,ttk.Entry,ttk.Combobox)):
            return
        self.toggle_pause()
        return 'break'

    def seek_relative(self,seconds):
        if self.ready:
            self.send('seek',seconds,'relative+exact')
        return 'break'

    def seek_key(self,event,seconds):
        if isinstance(event.widget,(tk.Text,tk.Entry,ttk.Entry,ttk.Combobox,ttk.Scale)):
            return
        return self.seek_relative(seconds)

    def seek_release(self,_=None):
        if self.ready:
            self.send('seek',self.progress.get(),'absolute+exact')
        self.dragging=False

    def adjacent(self,offset):
        if not self.current:
            return
        index=next((i for i,row in enumerate(self.playlist) if row['id']==self.current['id']),-1)+offset
        if 0<=index<len(self.playlist):
            self.load(self.playlist[index]['id'])

    def play_selected(self,_=None):
        selected=self.listbox.curselection()
        if selected:
            self.load(self.playlist[selected[0]]['id'])
        return 'break'

    def subtitle(self):
        path=filedialog.askopenfilename(parent=self,title='选择字幕（只读）',filetypes=[('字幕','*.srt *.ass *.ssa *.vtt'),('所有文件','*.*')])
        if path:
            self.send('sub-add',path,'select')

    def toggle_fullscreen(self):
        self.full=not self.full
        self.attributes('-fullscreen',self.full)
        if self.full:
            self.header.pack_forget()
            self.body.forget(self.side)
        else:
            self.header.pack(fill='x',before=self.body)
            self.body.add(self.side,weight=0)

    def close(self):
        if self.closed:
            return
        self.save_progress()
        self.closed=True
        if self.job:
            self.after_cancel(self.job)
        if self.engine:
            thread=self.engine.close()
            if thread:
                thread.join(.25)
        self.destroy()
        if getattr(self.app,'player',None) is self:
            self.app.player=None
