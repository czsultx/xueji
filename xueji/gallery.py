"""Virtualized cover grid backed by the existing catalog selection model."""
import math
import tkinter as tk
from tkinter import ttk


class Gallery(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.canvas = tk.Canvas(self, background='#F5F7FB', highlightthickness=0, takefocus=True)
        scroll = ttk.Scrollbar(self, orient='vertical', command=self.scroll)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.canvas.pack(fill='both', expand=True)
        self.job = None
        self.images = []
        self.anchor = None
        self.pending_item = None
        self.canvas.bind('<Configure>', self.schedule)
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.canvas.bind('<Return>', lambda _: self.app.activate_selection())
        self.canvas.bind('<BackSpace>', lambda _: self.app.go_parent())
        self.canvas.bind('<Control-a>', self.select_all)
        for key in ('Left', 'Right', 'Up', 'Down'):
            self.canvas.bind('<'+key+'>', lambda event, direction=key: self.arrow(direction, event))
        self.bind('<Destroy>', self.cleanup)

    def cleanup(self, event):
        if event.widget == self and self.job:
            self.after_cancel(self.job)
            self.job = None

    def schedule(self, *_):
        if self.job is None:
            self.job = self.after_idle(self.draw)

    def scroll(self, *args):
        self.canvas.yview(*args)
        self.schedule()

    def wheel(self, event):
        self.canvas.yview_scroll(-int(event.delta / 120) * 48, 'units')
        self.schedule()
        return 'break'

    def choose(self, item, event, favorite=False):
        tree = self.app.video_tree
        items = tree.get_children()
        if item not in items:
            return
        self.canvas.focus_set()
        selection = list(tree.selection())
        if not favorite and event.state & 1 and self.anchor in items:
            a, b = sorted((items.index(self.anchor), items.index(item)))
            selection = items[a:b+1]
        elif not favorite and event.state & 4:
            selection = [x for x in selection if x != item] if item in selection else [*selection, item]
            self.anchor = item
        else:
            selection = [item]
            self.anchor = item
        tree.selection_set(selection)
        tree.focus(item)
        self.app.on_video_selection()
        if favorite:
            self.app.toggle_favorite()
        self.schedule()

    def select_all(self, _):
        self.app.video_tree.selection_set(list(self.app.rows))
        self.app.on_video_selection()
        self.schedule()
        return 'break'

    def arrow(self, direction, event):
        items = self.app.video_tree.get_children()
        if not items:
            return 'break'
        selected = self.app.video_tree.focus()
        index = items.index(selected) if selected in items else 0
        columns = max(1, self.canvas.winfo_width() // 280)
        index = min(len(items)-1, max(0, index + {'Left':-1, 'Right':1, 'Up':-columns, 'Down':columns}[direction]))
        self.choose(items[index], event)
        height = math.ceil(len(items)/columns) * 262
        y = (index // columns) * 262
        top = self.canvas.canvasy(0)
        if y < top or y + 262 > top + self.canvas.winfo_height():
            self.canvas.yview_moveto(y / max(height, 1))
        return 'break'

    def rounded(self, x, y, w, h, fill, outline='', tag=''):
        r = 14
        return self.canvas.create_polygon(x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,
            x+w,y+h,x+w-r,y+h,x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y,
            smooth=True, fill=fill, outline=outline, width=2, tags=tag)

    def draw(self):
        self.job = None
        if not self.winfo_exists() or not self.winfo_manager():
            return
        canvas, app = self.canvas, self.app
        canvas.delete('all')
        self.images.clear()
        items = app.video_tree.get_children()
        width = max(280, canvas.winfo_width())
        columns = max(1, width // 280)
        card_width = (width - 16 * columns) / columns
        height = math.ceil(len(items) / columns) * 262
        canvas.configure(scrollregion=(0, 0, width, max(height, canvas.winfo_height())), yscrollincrement=1)
        if self.pending_item in items:
            y = (items.index(self.pending_item) // columns) * 262
            top = canvas.canvasy(0)
            if y < top:
                canvas.yview_moveto(y / max(height, 1))
            elif y + 262 > top + canvas.winfo_height():
                canvas.yview_moveto(max(0, y + 262 - canvas.winfo_height()) / max(height, 1))
        self.pending_item = None
        top, bottom = canvas.canvasy(0), canvas.canvasy(canvas.winfo_height())
        start = max(0, int(top // 262) * columns)
        stop = min(len(items), (int(bottom // 262) + 2) * columns)
        selected = set(app.video_tree.selection())
        for index in range(start, stop):
            item = items[index]
            x = (index % columns) * (card_width + 16)
            y = (index // columns) * 262 + 4
            tag = 'card:'+item
            self.rounded(x, y+2, card_width, 244, '#E9EDF5', tag=tag)
            self.rounded(x, y, card_width, 244, 'white', '#6F83EA' if item in selected else '', tag)
            row = app.rows.get(item)
            if row:
                image = app.cached_image(int(item))
                self.rounded(x+10, y+10, card_width-20, 144, '#EDF1FA', tag=tag)
                if image:
                    self.images.append(image[0])
                    canvas.create_image(x+card_width/2, y+82, image=image[0], tags=tag)
                else:
                    canvas.create_text(x+card_width/2, y+69, text='▷', fill='#9FAEE0', font=('Segoe UI', 32), tags=tag)
                    canvas.create_text(x+card_width/2, y+118, text='接入硬盘后可补充画面', fill='#8993A9', font=('Microsoft YaHei UI',9), tags=tag)
                name, subtitle = row['name'], ' · '.join(row['tags']) or '暂无标签'
                meta = row['source_name'] + '   /   ' + row['state']
                if row['missing']:
                    meta = '暂未找到原文件 · 存档已保留'
            else:
                folder = app.folder_rows[item]
                self.rounded(x+10,y+10,card_width-20,144,'#F1F3FE',tag=tag)
                canvas.create_rectangle(x+card_width/2-32,y+58,x+card_width/2-2,y+70,fill='#B5C0F1',outline='',tags=tag)
                self.rounded(x+card_width/2-32,y+66,68,48,'#CDD5F8',tag=tag)
                name, subtitle = folder['name'], f'{folder["video_count"]} 个视频 · 含子目录'
                meta = folder.get('kind', '文件夹') + '   /   双击进入'
            # Clip to two text lines without allowing long names to overlap metadata.
            short = name if len(name) <= 32 else name[:30]+'…'
            canvas.create_text(x+16,y+167,text=short,anchor='nw',width=card_width-32,
                               font=('Microsoft YaHei UI',11,'bold'),fill='#25324A',tags=tag)
            canvas.create_text(x+16,y+209,text=subtitle[:30],anchor='nw',font=('Microsoft YaHei UI',9),fill='#78849B',tags=tag)
            canvas.create_text(x+16,y+227,text=meta[:36],anchor='nw',font=('Microsoft YaHei UI',8),fill='#9AA4B6',tags=tag)
            canvas.tag_bind(tag,'<Button-1>',lambda event, key=item:self.choose(key,event))
            canvas.tag_bind(tag,'<Double-1>',lambda event:self.app.activate_selection())
            if row:
                heart = 'heart:'+item
                self.rounded(x+card_width-45,y+16,30,28,'white',tag=heart)
                canvas.create_text(x+card_width-30,y+30,text='♥' if row['favorite'] else '♡',
                                   fill='#E97C91' if row['favorite'] else '#8490AC',font=('Segoe UI',16),tags=heart)
                canvas.tag_bind(heart,'<Button-1>',lambda event,key=item:self.choose(key,event,True))
