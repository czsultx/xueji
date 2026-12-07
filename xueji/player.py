"""Learning playback window. Metadata is stored locally; media stays read-only."""
from pathlib import Path
import tempfile
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from .mpv_engine import MPV
from .thumbnails import extract_frame
from .paths import resolve_video
from .dialogs import NotesDialog, TagDialog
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
        self.full_dock_shown=False
        self.full_dock_until=0.0
        self.job=None
        self.last_save=time.monotonic()
        self.load_started=0.0
        self.position=0
        self.duration=0
        self.muted=False
        self.playlist=[]
        self.before_like=None
        self.before_like_video=None
        self.title('学迹 · 学习播放')
        prefs=getattr(app,'prefs',{})
        self.geometry(prefs.get('player_geometry','1160x740'))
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
            self.bind('<Up>',lambda event:self.volume_key(event,5))
            self.bind('<Down>',lambda event:self.volume_key(event,-5))
            self.bind('<KeyPress-f>',lambda event:self.fullscreen_key(event))
            self.bind('<KeyPress-F>',lambda event:self.fullscreen_key(event))
            self.bind('<KeyPress-m>',lambda event:self.mute_key(event))
            self.bind('<KeyPress-M>',lambda event:self.mute_key(event))
            self.send('set','volume',float(self.volume.get()))
            self.send('set','speed',self.speed.get())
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
        self.surface.bind('<Button-1>',lambda _:self.surface.focus_set())
        self.surface.bind('<Double-1>',lambda _:self.toggle_fullscreen())
        self.dock=ttk.Frame(left)
        self.dock.pack(fill='x')
        progress=ttk.Frame(self.dock,padding=(4,10,4,0))
        progress.pack(fill='x')
        self.progress=tk.DoubleVar(value=0)
        self.seek=ttk.Scale(progress,from_=0,to=1,variable=self.progress)
        self.seek.pack(fill='x')
        self.seek.bind('<ButtonPress-1>',self.seek_press)
        self.seek.bind('<B1-Motion>',self.seek_motion)
        self.seek.bind('<ButtonRelease-1>',self.seek_release)
        self.seek.bind('<KeyRelease-Left>',self.seek_keyboard)
        self.seek.bind('<KeyRelease-Right>',self.seek_keyboard)
        timing=ttk.Frame(self.dock,padding=(4,2,4,8))
        timing.pack(fill='x')
        self.time_var=tk.StringVar(value='0:00 / 0:00')
        self.status=tk.StringVar(value='准备播放')
        ttk.Label(timing,textvariable=self.time_var,style='Muted.TLabel').pack(side='left')
        ttk.Label(timing,textvariable=self.status,style='Muted.TLabel').pack(side='right')
        controls=ttk.Frame(self.dock,padding=(0,0,0,8))
        controls.pack(fill='x')
        self.prev=ttk.Button(controls,text='上一集',width=6,command=lambda:self.adjacent(-1))
        self.prev.pack(side='left')
        self.pause=ttk.Button(controls,text='暂停',width=6,style='Primary.TButton',command=self.toggle_pause)
        self.pause.pack(side='left',padx=6)
        self.next=ttk.Button(controls,text='下一集',width=6,command=lambda:self.adjacent(1))
        self.next.pack(side='left')
        # Handle Space before ttk's button binding can activate episode navigation.
        for button in (self.prev,self.next):
            button.bind('<KeyPress-space>',self.space)

        self.cover_button=ttk.Button(controls,text='设为封面',state='disabled',command=self.save_cover)
        self.cover_button.pack(side='left',padx=6)
        self.full_btn=ttk.Button(controls,text='全屏',width=6,command=self.toggle_fullscreen)
        self.full_btn.pack(side='right',padx=(6,0))
        ttk.Button(controls,text='字幕…',width=6,command=self.subtitle).pack(side='right')
        prefs=getattr(self.app,'prefs',{})
        saved_speed=str(prefs.get('player_speed','1.0'))
        if saved_speed not in ('0.5','0.75','1.0','1.25','1.5','1.75','2.0','3.0'):
            saved_speed='1.0'
        self.speed=tk.StringVar(value=saved_speed)
        speed=ttk.Combobox(controls,textvariable=self.speed,values=['0.5','0.75','1.0','1.25','1.5','1.75','2.0','3.0'],state='readonly',width=5)
        speed.pack(side='right',padx=8)
        speed.bind('<<ComboboxSelected>>',self.on_speed_selected)
        ttk.Label(controls,text='倍速').pack(side='right')
        audio=ttk.Frame(self.dock)
        audio.pack(fill='x')
        self.mute_btn=ttk.Button(audio,text='音量',width=4,command=self.toggle_mute)
        self.mute_btn.pack(side='left')
        saved_vol=float(prefs.get('player_volume',70))
        saved_vol=max(0.0,min(100.0,saved_vol))
        self.volume=tk.DoubleVar(value=saved_vol)
        ttk.Scale(audio,from_=0,to=100,variable=self.volume,length=150,
                  command=self.on_volume_change).pack(side='left',padx=8)
        self.vol_label=ttk.Label(audio,text=f'{int(round(saved_vol))}%',style='Muted.TLabel',width=4)
        self.vol_label.pack(side='left')
        ttk.Label(audio,text='空格暂停 · ←→ 5秒 · ↑↓ 音量 · F/F11 全屏 · M 静音',style='Muted.TLabel').pack(side='right')
        tag_bar=ttk.Frame(self.dock)
        tag_bar.pack(fill='x',pady=(4,0))
        self.like_button=ttk.Button(tag_bar,text='♡ 喜欢',command=self.toggle_like,state='disabled')
        self.like_menu=tk.Menu(self,tearoff=False)
        self.app.add_like_count_menu(self.like_menu,player=self)
        self.like_menu.add_command(label='不喜欢（清零）',command=lambda:self.toggle_like(False))
        self.like_button.bind('<Button-3>',lambda e:self.like_menu.tk_popup(e.x_root,e.y_root))
        self.like_button.pack(side='left',padx=(0,6))
        ttk.Button(tag_bar,text='打标签',command=self.edit_tags).pack(side='left')
        self.tag_text=tk.StringVar(self)
        ttk.Label(tag_bar,textvariable=self.tag_text,wraplength=410).pack(side='left',padx=8)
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
        saved_mode=prefs.get('player_list_mode','文字列表')
        if saved_mode not in ('文字列表','封面列表'):
            saved_mode='文字列表'
        self.list_mode=tk.StringVar(self,saved_mode)
        modes=ttk.Frame(listing)
        modes.pack(fill='x',pady=(0,6))
        for name in ('文字列表','封面列表'):
            ttk.Radiobutton(modes,text=name,value=name,variable=self.list_mode,
                            command=self.change_list_mode).pack(side='left')
        self.return_button=ttk.Button(listing,text='返回原位置',command=self.return_before_like,state='disabled')
        self.return_button.pack(anchor='w',pady=(0,4))
        ttk.Style(self).configure('PlaylistCovers.Treeview',rowheight=54)
        self.track_tree=ttk.Treeview(listing,show='tree',selectmode='browse',
                                     style='PlaylistCovers.Treeview' if saved_mode=='封面列表' else 'Treeview')
        self.track_tree.column('#0',width=200,minwidth=100)
        self.track_scroll=ttk.Scrollbar(listing,command=self.track_tree.yview)
        self.track_tree.configure(yscrollcommand=self.playlist_scrolled)
        self.track_scroll.pack(side='right',fill='y')
        self.track_tree.pack(fill='both',expand=True)
        self.track_tree.bind('<Double-1>',self.play_selected)
        self.track_tree.bind('<Return>',self.play_selected)
        self.track_menu=tk.Menu(self,tearoff=False)
        self.track_tree.bind('<Button-3>',self.track_like_menu)
        self.track_images={}
        self.image_job=None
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

    def on_speed_selected(self, _=None):
        self.send('set','speed',self.speed.get())
        self.surface.focus_set()

    def on_volume_change(self, value):
        vol=max(0.0,min(100.0,float(value)))
        self.vol_label.configure(text=f'{int(round(vol))}%')
        if self.muted and vol > 0:
            self.muted=False
            self.mute_btn.configure(text='音量')
            self.send('set','mute','no')
        self.send('set','volume',vol)

    def toggle_mute(self):
        self.muted=not self.muted
        self.mute_btn.configure(text='静音' if self.muted else '音量')
        self.send('set','mute','yes' if self.muted else 'no')
        self.status.set('已静音' if self.muted else f'音量 {int(round(self.volume.get()))}%')

    def load(self,video_id):
        if self.loading and self.current and self.current['id']==video_id and time.monotonic()-self.load_started < 2.0:
            self.status.set('正在加载，请稍候…')
            return
        video=self.app.store.video(video_id)
        path=resolve_video(video['root'],video['relative_path'])
        if not path.is_file():
            messagebox.showinfo('视频暂不可用','请接入对应硬盘，或在资料库中重新定位文件。',parent=self)
            return
        self.save_progress()
        if self.current and (self.current['source_id'],self.current['relative_path'].rpartition('/')[0]) != (
                video['source_id'],video['relative_path'].rpartition('/')[0]):
            self.before_like=None
            self.before_like_video=None
            self.return_button.configure(state='disabled')
        self.current=video
        self.show_like(video['favorite'])
        self.ready=False
        self.loading=True
        self.load_started=time.monotonic()
        self.cover_button.configure(state='disabled')
        self.position=self.duration=0
        self.name.set(video['name'])
        self.title(video['name']+' · 学迹')
        self.status.set('正在加载…')
        folder=video['relative_path'].rpartition('/')[0]
        self.path_var.set(video['source_name']+' / '+(folder or '根目录'))
        self.rebuild_playlist()
        self.tag_text.set(' · '.join(video['tags']) or '暂无标签')
        self.show_note()
        self.markers_panel.refresh(sync=True)
        progress=self.app.store.playback(video_id)
        start=progress['position'] if progress else 0
        if progress and progress['duration'] and start >= progress['duration']-3:
            start=0
        self.resume_start=start
        self.engine.load(path,start)
        return True

    def rebuild_playlist(self):
        video=self.current
        video_id=video['id']
        folder=video['relative_path'].rpartition('/')[0]
        self.playlist=self.app.store.videos(source_id=video['source_id'],folder=folder or None,recursive=False)
        self.playlist.sort(key=lambda row: -row['favorite'])
        self.track_tree.delete(*self.track_tree.get_children())
        self.track_images.clear()
        selected=0
        for index,row in enumerate(self.playlist):
            self.track_tree.insert('','end',iid=str(row['id']),text=(f'♥{row["favorite"]} ' if row['favorite'] else '')+('△ ' if row['missing'] else '')+row['name'])
            if row['id']==video_id:
                selected=index
        self.track_tree.selection_set(str(video_id))
        self.track_tree.focus(str(video_id))
        self.track_tree.see(str(video_id))
        self.schedule_track_images()
        self.prev.configure(state='normal' if selected else 'disabled')
        self.next.configure(state='normal' if selected<len(self.playlist)-1 else 'disabled')

    def show_like(self, liked):
        self.like_button.configure(text=f'♥ 喜欢 {liked} 次' if liked else '♡ 喜欢',state='normal')

    def sync_like(self):
        if self.current and not self.closed:
            self.show_like(self.app.store.is_favorite(self.current['id']))
            self.rebuild_playlist()

    def remember_before_like(self,video_id):
        tree=self.track_tree
        items=tree.get_children()
        if not items:
            return
        top=min(len(items)-1,round(tree.yview()[0]*len(items)))
        anchor=top
        if items[top]==str(video_id) and len(items)>1:
            anchor=top+1 if top+1<len(items) else top-1
        following=tree.next(str(video_id)) if tree.exists(str(video_id)) else ''
        self.before_like=(items[anchor],anchor-top,top,following)
        self.return_button.configure(state='normal',text='返回并播放下一集' if following else '返回原位置')

    def return_before_like(self):
        if self.before_like is None:
            return
        tree=self.track_tree
        anchor,offset,top,following=self.before_like
        if following and tree.exists(following):
            if not self.load(int(following)):
                return
        elif following:
            self.status.set('原来的下一集已移出列表，已返回原位置。')
        items=tree.get_children()
        if items:
            if tree.exists(anchor):
                top=tree.index(anchor)-offset
            tree.yview_moveto(max(0,top)/len(items))
            self.schedule_track_images()
        self.before_like=None
        self.return_button.configure(state='disabled',text='返回原位置')

    def track_like_menu(self,event):
        item=self.track_tree.identify_row(event.y)
        if not item:
            return
        self.track_menu.delete(0,'end')
        self.track_menu.add_command(label='喜欢 +1',command=lambda:self.toggle_like(True,int(item)))
        self.app.add_like_count_menu(self.track_menu,vid=int(item),player=self)
        self.track_menu.add_command(label='不喜欢（清零）',command=lambda:self.toggle_like(False,int(item)))
        self.track_menu.tk_popup(event.x_root,event.y_root)

    def toggle_like(self,add=True,video_id=None):
        if not self.current or self.closed:
            return
        vid=video_id if video_id is not None else self.current['id']
        self.app.flush_editor()
        if self.before_like is None or self.before_like_video!=vid:
            self.remember_before_like(vid)
            self.before_like_video=vid
        if add:
            self.app.store.add_like([vid])
        else:
            self.app.store.set_favorite([vid],False)
        self.show_like(self.app.store.is_favorite(self.current['id']))
        self.app.refresh_all()

    def edit_tags(self):
        if not self.current:
            return
        self.app.flush_editor()
        vid=self.current['id']
        store=self.app.store
        result=TagDialog(self,[tag for tag,_ in store.tags()],initial=store.video(vid)['tags']).result
        if result is not None:
            video=store.video(vid)
            store.edit_video(vid,result,video['notes'],video['state'])
            self.tag_text.set(' · '.join(result) or '暂无标签')
            self.app.refresh_all()

    def change_list_mode(self):
        covers=self.list_mode.get()=='封面列表'
        self.track_tree.configure(style='PlaylistCovers.Treeview' if covers else 'Treeview')
        if self.current:
            self.track_tree.see(str(self.current['id']))
        self.schedule_track_images()

    def playlist_scrolled(self,first,last):
        self.track_scroll.set(first,last)
        self.schedule_track_images()

    def schedule_track_images(self):
        if self.image_job is None and not self.closed:
            self.image_job=self.after_idle(self.paint_track_images)

    def paint_track_images(self):
        self.image_job=None
        visible=set()
        if self.list_mode.get()=='封面列表':
            tree=self.track_tree
            visible={tree.identify_row(y) for y in range(0,tree.winfo_height(),12)}
            visible.add(tree.identify_row(max(0,tree.winfo_height()-1)))
            visible.discard('')
        for item in self.track_images.keys()-visible:
            if self.track_tree.exists(item):
                self.track_tree.item(item,image='')
            del self.track_images[item]
        for item in visible-self.track_images.keys():
            pair=self.app.cached_image(int(item))
            image=pair[1] if pair else self.app.placeholder
            self.track_images[item]=image
            self.track_tree.item(item,image=image)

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
                if self.loading:
                    self.app.record_video_open(self.current['id'])
                self.ready=True
                self.loading=False
                self.position=self.resume_start
                self.send('set','speed',self.speed.get())
                self.send('set','volume',float(self.volume.get()))
                self.send('set','mute','yes' if self.muted else 'no')
                self.send('set','pause','no')
                self.status.set('已继续上次进度' if self.resume_start else '正在播放')
            elif kind=='error':
                self.status.set('播放失败：'+str(value))
                self.loading=False
                self.ready=False
            elif kind=='warning':
                self.status.set('操作未完成：'+str(value))
        values=self.engine.values
        self.cover_button.configure(state='normal' if self.ready and values.get('pause') else 'disabled')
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
        if self.full:
            self.update_fullscreen_dock()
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

    def volume_key(self,event,delta):
        if isinstance(event.widget,(tk.Text,tk.Entry,ttk.Entry,ttk.Combobox,ttk.Treeview)):
            return
        vol=max(0.0,min(100.0,float(self.volume.get())+delta))
        self.volume.set(vol)
        self.on_volume_change(vol)
        self.status.set(f'音量 {int(round(vol))}%')
        return 'break'

    def fullscreen_key(self,event):
        if isinstance(event.widget,(tk.Text,tk.Entry,ttk.Entry,ttk.Combobox)):
            return
        self.toggle_fullscreen()
        return 'break'

    def mute_key(self,event):
        if isinstance(event.widget,(tk.Text,tk.Entry,ttk.Entry,ttk.Combobox)):
            return
        self.toggle_mute()
        return 'break'

    def seek_press(self,event):
        if self.ready and self.duration>0:
            self.dragging=True
            self.seek_motion(event)
        return 'break'

    def seek_motion(self,event):
        if self.dragging:
            target=max(0,min(self.duration,float(self.seek.get(event.x,event.y))))
            self.progress.set(target)
            self.time_var.set(clock_text(target)+' / '+clock_text(self.duration))
        return 'break'

    def seek_release(self,event):
        if self.dragging:
            self.seek_motion(event)
            self.dragging=False
            self.seek_keyboard(event)
        return 'break'

    def seek_keyboard(self,event):
        if self.ready and self.duration>0:
            self.send('seek',self.progress.get(),'absolute+exact')
        return 'break'

    def save_cover(self):
        if not self.ready or not self.engine.values.get('pause'):
            return
        try:
            with tempfile.TemporaryDirectory(prefix='xueji-cover-') as temp:
                frame=Path(temp)/'frame.png'
                self.engine.screenshot(frame)
                image=extract_frame(frame, still=True)
            if not self.app.store.set_thumbnail(self.current,image):
                raise ValueError('视频存档已变化，请重新打开视频。')
        except (OSError,RuntimeError,ValueError) as exc:
            self.status.set('封面保存失败：'+str(exc))
            return
        self.app.refresh_all()
        self.track_images.pop(str(self.current['id']),None)
        self.schedule_track_images()
        self.status.set('当前画面已设为封面')

    def adjacent(self,offset):
        if not self.current:
            return
        index=next((i for i,row in enumerate(self.playlist) if row['id']==self.current['id']),-1)+offset
        if 0<=index<len(self.playlist):
            self.load(self.playlist[index]['id'])

    def play_selected(self,event=None):
        if event is not None and event.type==tk.EventType.ButtonPress:
            item=self.track_tree.identify_row(event.y)
        else:
            selected=self.track_tree.selection()
            item=selected[0] if selected else None
        if item:
            self.load(int(item))
        return 'break'

    def subtitle(self):
        path=filedialog.askopenfilename(parent=self,title='选择字幕（只读）',filetypes=[('字幕','*.srt *.ass *.ssa *.vtt'),('所有文件','*.*')])
        if path:
            self.send('sub-add',path,'select')

    def update_fullscreen_dock(self):
        try:
            py=self.winfo_pointery()
            bottom=self.winfo_rooty()+self.winfo_height()
            near_bottom=(bottom-py)<=120 and py<=bottom
        except tk.TclError:
            near_bottom=False
        now=time.monotonic()
        if near_bottom or self.dragging:
            self.full_dock_until=now+2.2
            if not self.full_dock_shown:
                self.dock.pack(fill='x')
                self.full_dock_shown=True
        elif self.full_dock_shown and now>=self.full_dock_until:
            self.dock.pack_forget()
            self.full_dock_shown=False

    def toggle_fullscreen(self):
        self.full=not self.full
        self.attributes('-fullscreen',self.full)
        if self.full:
            self.header.pack_forget()
            self.body.forget(self.side)
            self.body.pack_configure(padx=0,pady=0)
            self.dock.pack_forget()
            self.full_dock_shown=False
            self.full_btn.configure(text='退出全屏')
            self.configure(bg='#10131B')
        else:
            self.configure(bg='#F5F7FB')
            self.body.pack_configure(padx=18,pady=(0,16))
            self.header.pack(fill='x',before=self.body)
            self.body.add(self.side,weight=0)
            if not self.full_dock_shown:
                self.dock.pack(fill='x')
            self.full_dock_shown=True
            self.full_btn.configure(text='全屏')
        self.surface.focus_set()

    def close(self):
        if self.closed:
            return
        self.save_progress()
        prefs=getattr(self.app,'prefs',None)
        if isinstance(prefs,dict):
            prefs['player_volume']=round(float(self.volume.get()),1)
            prefs['player_speed']=self.speed.get()
            prefs['player_list_mode']=self.list_mode.get()
            if not self.full:
                try:
                    prefs['player_geometry']=self.geometry()
                except tk.TclError:
                    pass
            if hasattr(self.app,'save_prefs'):
                self.app.save_prefs()
        self.closed=True
        if self.image_job is not None:
            self.after_cancel(self.image_job)
        if self.job:
            self.after_cancel(self.job)
        if self.engine:
            thread=self.engine.close()
            if thread:
                thread.join(2.0)
        self.destroy()
        if getattr(self.app,'player',None) is self:
            self.app.player=None
