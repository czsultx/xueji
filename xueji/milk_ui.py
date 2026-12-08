"""Embedded desktop view for milk logging timeline and annual per-video statistics."""
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox

from .dialogs import MilkDialog
from .formatting import clock_text

BG = '#F5F7FB'
INK = '#25324A'
MUTED = '#8B95A8'
TEAL = '#6578D9'
AMBER = '#D98A3C'
AMBER_LIGHT = '#FCEBD5'
BAR_EMPTY = '#E7ECF4'
WEEKDAYS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')


def _format_date_heading(date_str, count):
    try:
        wd = WEEKDAYS[datetime.strptime(date_str, '%Y-%m-%d').weekday()]
        return f'{date_str}（{wd}） · {count} 杯'
    except ValueError:
        return f'{date_str} · {count} 杯'


class MilkView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.selected_year = datetime.now().year
        self.selected_month = None
        self.filter_video = None  # None or {'video_id': int|None, 'snapshot_key': tuple|None, 'label': str}
        self.timeline_rows = {}
        self.video_rows = {}
        self.monthly_counts = [0] * 12
        self.bar_regions = []
        self._last_sig = None
        self._poll_job = None
        self._search_job = None
        self._year_choices = []

        self.build()
        self.bind('<Destroy>', self._on_destroy)

    def build(self):
        # 1. Top title & year selector
        top = ttk.Frame(self)
        top.pack(fill='x')
        ttk.Label(top, text='🥛 牛奶记录与统计', font=('Microsoft YaHei UI', 20, 'bold')).pack(side='left')
        ttk.Button(top, text='↻ 刷新', command=self.refresh, width=7).pack(side='right')
        self.year_var = tk.StringVar(value=f'{self.selected_year} 年')
        self.year_combo = ttk.Combobox(top, textvariable=self.year_var, state='readonly', width=11)
        self.year_combo.pack(side='right', padx=(6, 8))
        self.year_combo.bind('<<ComboboxSelected>>', self._on_year_changed)
        ttk.Label(top, text='统计周期', style='Muted.TLabel').pack(side='right')

        # 2. Summary cards strip
        cards = ttk.Frame(self)
        cards.pack(fill='x', pady=(12, 10))
        for i in range(4):
            cards.columnconfigure(i, weight=1, uniform='milk_card')
        self.card_titles = []
        self.card_values = []
        self.card_subs = []
        defaults = [
            ('本年牛奶', '0 杯', '今日 0 杯 · 本月 0 杯', AMBER),
            ('打卡天数', '0 天', '保持节奏', TEAL),
            ('涉及视频', '0 个', '本周期去重统计', TEAL),
            ('年度最爱', '暂无记录', '点击可筛选时间线', INK),
        ]
        for idx, (title, val, sub, color) in enumerate(defaults):
            card = ttk.Frame(cards, style='Card.TFrame', padding=(14, 11))
            card.grid(row=0, column=idx, sticky='nsew', padx=(0 if idx == 0 else 8, 0))
            t_var = tk.StringVar(value=title)
            v_var = tk.StringVar(value=val)
            s_var = tk.StringVar(value=sub)
            ttk.Label(card, textvariable=t_var, style='CardMuted.TLabel').pack(anchor='w')
            v_lbl = ttk.Label(
                card, textvariable=v_var, style='Card.TLabel', foreground=color,
                font=('Microsoft YaHei UI', 14 if idx == 3 else 17, 'bold'),
            )
            v_lbl.pack(anchor='w', pady=(4, 2))
            ttk.Label(card, textvariable=s_var, style='CardMuted.TLabel').pack(anchor='w')
            if idx == 3:
                for w in (card, v_lbl):
                    w.configure(cursor='hand2')
                    w.bind('<Button-1>', lambda _: self._filter_top_video())
            self.card_titles.append(t_var)
            self.card_values.append(v_var)
            self.card_subs.append(s_var)
        self._top_video = None

        # 3. Monthly distribution chart card
        chart_card = ttk.Frame(self, style='Card.TFrame', padding=(14, 10, 14, 8))
        chart_card.pack(fill='x', pady=(0, 10))
        chart_head = ttk.Frame(chart_card, style='Card.TFrame')
        chart_head.pack(fill='x')
        self.chart_title_var = tk.StringVar(value='月度分布（点击柱条可筛选月份）')
        ttk.Label(chart_head, textvariable=self.chart_title_var, style='CardMuted.TLabel').pack(side='left')
        self.chart_hint_var = tk.StringVar(value='')
        ttk.Label(chart_head, textvariable=self.chart_hint_var, style='CardMuted.TLabel', foreground=AMBER).pack(side='right')
        self.chart_canvas = tk.Canvas(chart_card, height=84, background='white', highlightthickness=0, cursor='hand2')
        self.chart_canvas.pack(fill='x', pady=(4, 0))
        self.chart_canvas.bind('<Configure>', lambda _: self._draw_chart())
        self.chart_canvas.bind('<Button-1>', self._on_chart_click)

        # 4. Search & filter chip row
        search_row = ttk.Frame(self)
        search_row.pack(fill='x', pady=(0, 8))
        ttk.Label(search_row, text='搜索记录', style='Muted.TLabel').pack(side='left', padx=(0, 10))
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(search_row, textvariable=self.search_var)
        self.search_entry.pack(side='left', fill='x', expand=True)
        self.search_entry.bind('<Escape>', lambda _: (self.search_var.set(''), 'break')[1])
        self.search_var.trace_add('write', self._schedule_search)
        ttk.Button(search_row, text='清空', command=lambda: self.search_var.set(''), width=4).pack(side='left', padx=(6, 0))

        self.filter_bar = ttk.Frame(self)
        self.filter_label_var = tk.StringVar()
        ttk.Label(self.filter_bar, textvariable=self.filter_label_var, foreground=AMBER).pack(side='left')
        ttk.Button(self.filter_bar, text='✕ 清除筛选', command=self.clear_filters, width=9).pack(side='left', padx=(10, 0))

        # 5. Notebook with Timeline & Per-Video Stats
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill='both', expand=True)

        # --- Tab 1: Timeline ---
        timeline_tab = ttk.Frame(self.notebook, padding=(0, 8, 0, 0))
        self.notebook.add(timeline_tab, text='📅 牛奶时间线（哪一天 × 哪个视频）')
        tl_tools = ttk.Frame(timeline_tab)
        tl_tools.pack(fill='x', pady=(0, 8))
        self.tl_play_btn = ttk.Button(tl_tools, text='▶ 从记录时刻播放', style='Primary.TButton', command=self._play_selected_log, state='disabled')
        self.tl_play_btn.pack(side='left', padx=(0, 6))
        self.tl_note_btn = ttk.Button(tl_tools, text='✎ 编辑备注', command=self._edit_selected_log_note, state='disabled')
        self.tl_note_btn.pack(side='left', padx=(0, 6))
        self.tl_del_btn = ttk.Button(tl_tools, text='🗑 删除记录', command=self._delete_selected_log, state='disabled')
        self.tl_del_btn.pack(side='left')
        self.tl_count_var = tk.StringVar(value='0 条记录')
        ttk.Label(tl_tools, textvariable=self.tl_count_var, style='Muted.TLabel').pack(side='right')

        tl_box = ttk.Frame(timeline_tab, style='Card.TFrame')
        tl_box.pack(fill='both', expand=True)
        tl_cols = ('video', 'position', 'note', 'source')
        self.timeline_tree = ttk.Treeview(tl_box, columns=tl_cols, show='tree headings', selectmode='browse')
        self.timeline_tree.heading('#0', text='日期 / 时间')
        self.timeline_tree.column('#0', width=185, minwidth=140, stretch=False)
        for col, text, width, stretch, anchor in (
            ('video', '视频名称', 260, True, 'w'),
            ('position', '视频位置', 82, False, 'center'),
            ('note', '备注', 200, True, 'w'),
            ('source', '资料源', 110, False, 'w'),
        ):
            self.timeline_tree.heading(col, text=text)
            self.timeline_tree.column(col, width=width, minwidth=68, stretch=stretch, anchor=anchor)
        tl_vs = ttk.Scrollbar(tl_box, orient='vertical', command=self.timeline_tree.yview)
        self.timeline_tree.configure(yscrollcommand=tl_vs.set)
        tl_vs.pack(side='right', fill='y')
        self.timeline_tree.pack(side='left', fill='both', expand=True)
        self.timeline_tree.tag_configure('date_group', background='#F1F4FA', foreground=INK, font=('Microsoft YaHei UI', 10, 'bold'))
        self.timeline_tree.tag_configure('removed', foreground='#AE7644')
        self.timeline_tree.bind('<<TreeviewSelect>>', self._on_timeline_select)
        self.timeline_tree.bind('<Double-1>', self._on_timeline_double_click)
        self.timeline_tree.bind('<Return>', lambda _: self._play_selected_log())
        self.timeline_tree.bind('<Delete>', lambda _: self._delete_selected_log())
        self.timeline_tree.bind('<Button-3>', self._timeline_context_menu)

        self.tl_empty = tk.Label(
            tl_box, text='暂无牛奶记录\n在 PC、手机网页或 Android 播放视频时点击「🥛 牛奶」即可记录',
            background='white', foreground=MUTED, justify='center', font=('Microsoft YaHei UI', 10),
        )

        # --- Tab 2: Per-Video Annual Stats ---
        stats_tab = ttk.Frame(self.notebook, padding=(0, 8, 0, 0))
        self.notebook.add(stats_tab, text='🏆 视频年度统计')
        st_tools = ttk.Frame(stats_tab)
        st_tools.pack(fill='x', pady=(0, 8))
        self.st_play_btn = ttk.Button(st_tools, text='▶ 播放视频', style='Primary.TButton', command=self._play_selected_stat, state='disabled')
        self.st_play_btn.pack(side='left', padx=(0, 6))
        self.st_timeline_btn = ttk.Button(st_tools, text='📅 查看时间线', command=self._view_selected_stat_timeline, state='disabled')
        self.st_timeline_btn.pack(side='left', padx=(0, 6))
        self.st_add_btn = ttk.Button(st_tools, text='🥛 再记一杯', command=self._add_milk_for_selected_stat, state='disabled')
        self.st_add_btn.pack(side='left')
        self.st_count_var = tk.StringVar(value='0 个视频')
        ttk.Label(st_tools, textvariable=self.st_count_var, style='Muted.TLabel').pack(side='right')
        self.sort_var = tk.StringVar(value='按本年杯数')
        self.sort_combo = ttk.Combobox(
            st_tools, textvariable=self.sort_var,
            values=('按本年杯数', '按累计杯数', '按最近记录'),
            state='readonly', width=11,
        )
        self.sort_combo.pack(side='right', padx=(6, 12))
        self.sort_combo.bind('<<ComboboxSelected>>', lambda _: self._refresh_tables())
        ttk.Label(st_tools, text='排序', style='Muted.TLabel').pack(side='right')

        st_box = ttk.Frame(stats_tab, style='Card.TFrame')
        st_box.pack(fill='both', expand=True)
        st_cols = ('rank', 'video', 'year_count', 'total_count', 'days', 'last', 'source')
        self.stats_tree = ttk.Treeview(st_box, columns=st_cols, show='headings', selectmode='browse')
        for col, text, width, stretch, anchor in (
            ('rank', '排名', 56, False, 'center'),
            ('video', '视频名称', 280, True, 'w'),
            ('year_count', '本年杯数', 88, False, 'center'),
            ('total_count', '累计杯数', 84, False, 'center'),
            ('days', '打卡天数', 80, False, 'center'),
            ('last', '最近一次', 142, False, 'center'),
            ('source', '资料源', 110, False, 'w'),
        ):
            self.stats_tree.heading(col, text=text)
            self.stats_tree.column(col, width=width, minwidth=52, stretch=stretch, anchor=anchor)
        st_vs = ttk.Scrollbar(st_box, orient='vertical', command=self.stats_tree.yview)
        self.stats_tree.configure(yscrollcommand=st_vs.set)
        st_vs.pack(side='right', fill='y')
        self.stats_tree.pack(side='left', fill='both', expand=True)
        self.stats_tree.tag_configure('odd', background='#F8FAFB')
        self.stats_tree.tag_configure('top', foreground=AMBER, font=('Microsoft YaHei UI', 10, 'bold'))
        self.stats_tree.tag_configure('removed', foreground='#AE7644')
        self.stats_tree.bind('<<TreeviewSelect>>', self._on_stats_select)
        self.stats_tree.bind('<Double-1>', lambda _: self._play_or_inspect_stat())
        self.stats_tree.bind('<Return>', lambda _: self._play_or_inspect_stat())
        self.stats_tree.bind('<Button-3>', self._stats_context_menu)

        self.st_empty = tk.Label(
            st_box, text='当前统计周期内暂无视频牛奶记录',
            background='white', foreground=MUTED, justify='center', font=('Microsoft YaHei UI', 10),
        )

    def _on_destroy(self, event):
        if event.widget == self:
            self.stop_polling()
            if self._search_job is not None:
                try:
                    self.after_cancel(self._search_job)
                except tk.TclError:
                    pass
                self._search_job = None

    def start_polling(self):
        self.stop_polling()
        self._last_sig = self.app.store.milk_signature()
        self._poll_job = self.after(3000, self._poll_changes)

    def stop_polling(self):
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None

    def _poll_changes(self):
        self._poll_job = None
        if not self.winfo_exists() or not self.winfo_manager():
            return
        try:
            sig = self.app.store.milk_signature()
            if sig != self._last_sig:
                self._last_sig = sig
                self.refresh()
                self.app.refresh_nav_milk_badge()
        except Exception:
            pass
        if self.winfo_exists() and self.winfo_manager():
            self._poll_job = self.after(3000, self._poll_changes)

    def focus_search(self):
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, 'end')
        return 'break'

    def _schedule_search(self, *_):
        if self._search_job is not None:
            self.after_cancel(self._search_job)
        self._search_job = self.after(200, self._run_search)

    def _run_search(self):
        self._search_job = None
        self._refresh_tables()

    def _on_year_changed(self, _=None):
        idx = self.year_combo.current()
        if 0 <= idx < len(self._year_choices):
            self.selected_year = self._year_choices[idx]
            self.selected_month = None
            self.refresh()

    def clear_filters(self):
        self.selected_month = None
        self.filter_video = None
        self._update_filter_bar()
        self._draw_chart()
        self._refresh_tables()

    def _update_filter_bar(self):
        parts = []
        if self.selected_month is not None:
            prefix = f'{self.selected_year} 年 ' if self.selected_year is not None else '历年 '
            parts.append(f'月份：{prefix}{self.selected_month} 月')
        if self.filter_video is not None:
            parts.append(f'视频：{self.filter_video["label"]}')
        if parts:
            self.filter_label_var.set('当前筛选：' + '  ·  '.join(parts))
            if not self.filter_bar.winfo_manager():
                self.filter_bar.pack(fill='x', pady=(0, 8), before=self.notebook)
        else:
            self.filter_bar.pack_forget()

    def refresh(self):
        store = self.app.store
        self._last_sig = store.milk_signature()
        cur_year = datetime.now().year
        years = sorted(set(store.milk_years()) | {cur_year}, reverse=True)
        self._year_choices = [*years, None]
        labels = [f'{y} 年' for y in years] + ['全部年份']
        self.year_combo.configure(values=labels)
        if self.selected_year not in self._year_choices:
            self.selected_year = cur_year
        self.year_combo.current(self._year_choices.index(self.selected_year))

        summary = store.milk_summary(year=self.selected_year)
        period_name = f'{self.selected_year} 年' if self.selected_year is not None else '全部累计'
        self.card_titles[0].set(f'{period_name}牛奶')
        self.card_values[0].set(f'{summary["total"]:,} 杯')
        if self.selected_year is None or self.selected_year == cur_year:
            self.card_subs[0].set(f'今日 {summary["today"]} 杯  ·  本月 {summary["this_month"]} 杯')
        else:
            self.card_subs[0].set(f'{self.selected_year} 年全年合计')

        self.card_values[1].set(f'{summary["days"]:,} 天')
        avg = (summary['total'] / summary['days']) if summary['days'] else 0.0
        self.card_subs[1].set(f'日均 {avg:.2f} 杯' if summary['days'] else '尚未打卡')

        self.card_values[2].set(f'{summary["videos"]:,} 个')
        self.card_subs[2].set('去重统计（已删视频保留历史）')

        top = summary['top_video']
        self._top_video = top
        self.card_titles[3].set('本周期最爱视频')
        if top:
            name = top['video_name']
            short = name if len(name) <= 14 else name[:13] + '…'
            self.card_values[3].set(short)
            self.card_subs[3].set(f'{period_name} {top["year_count"]} 杯 · 累计 {top["total_count"]} 杯（点击查看）')
        else:
            self.card_values[3].set('暂无记录')
            self.card_subs[3].set('播放视频时点击「🥛 牛奶」')

        self.monthly_counts = list(summary['monthly'])
        self.chart_title_var.set(
            f'{self.selected_year} 年月度分布（点击柱条可筛选）' if self.selected_year is not None
            else '历年各月合计分布（点击柱条可筛选）'
        )
        self.chart_hint_var.set(f'已选 {self.selected_month} 月（再点取消）' if self.selected_month else '')
        self._draw_chart()

        col_title = '总杯数' if self.selected_year is None else f'{self.selected_year}年杯数'
        self.stats_tree.heading('year_count', text=col_title)
        self._update_filter_bar()
        self._refresh_tables()

    def _draw_chart(self):
        c = self.chart_canvas
        if not c.winfo_exists():
            return
        w = max(c.winfo_width(), 360)
        h = max(c.winfo_height(), 84)
        c.delete('all')
        self.bar_regions = []
        max_val = max(self.monthly_counts) if any(self.monthly_counts) else 1
        pad_x = 12
        top_pad = 18
        bot_pad = 22
        plot_h = max(16, h - top_pad - bot_pad)
        slot_w = (w - 2 * pad_x) / 12.0
        bar_w = max(14, min(36, slot_w * 0.54))
        now = datetime.now()
        is_cur_year = self.selected_year == now.year

        for idx, cnt in enumerate(self.monthly_counts):
            month = idx + 1
            cx = pad_x + slot_w * (idx + 0.5)
            x1 = cx - bar_w / 2
            x2 = cx + bar_w / 2
            self.bar_regions.append((pad_x + slot_w * idx, pad_x + slot_w * (idx + 1), month))
            selected = self.selected_month == month
            if selected:
                c.create_rectangle(
                    pad_x + slot_w * idx + 2, 2, pad_x + slot_w * (idx + 1) - 2, h - 2,
                    fill=AMBER_LIGHT, outline='',
                )
            y_base = h - bot_pad
            if cnt > 0:
                bar_h = max(6, int(plot_h * (cnt / max_val)))
                y_top = y_base - bar_h
                fill = AMBER if selected else (TEAL if not (is_cur_year and month == now.month) else '#4D61C9')
                c.create_rectangle(x1, y_top, x2, y_base, fill=fill, outline='')
                c.create_text(cx, y_top - 8, text=str(cnt), fill=AMBER if selected else INK, font=('Microsoft YaHei UI', 8, 'bold'))
            else:
                c.create_rectangle(x1, y_base - 3, x2, y_base, fill=BAR_EMPTY, outline='')
            lbl_color = AMBER if selected else (INK if is_cur_year and month == now.month else MUTED)
            c.create_text(cx, h - 10, text=f'{month}月', fill=lbl_color, font=('Microsoft YaHei UI', 8, 'bold' if selected else 'normal'))

    def _on_chart_click(self, event):
        for x1, x2, month in self.bar_regions:
            if x1 <= event.x <= x2:
                self.selected_month = None if self.selected_month == month else month
                self.chart_hint_var.set(f'已选 {self.selected_month} 月（再点取消）' if self.selected_month else '')
                self._update_filter_bar()
                self._draw_chart()
                self._refresh_tables()
                return

    def _refresh_tables(self):
        store = self.app.store
        query = self.search_var.get()

        # 1. Refresh Timeline (grouped by date)
        vid_filter = self.filter_video['video_id'] if self.filter_video else None
        snap_filter = self.filter_video['snapshot_key'] if self.filter_video else None
        logs = store.milk_timeline(
            year=self.selected_year,
            month=self.selected_month,
            video_id=vid_filter,
            snapshot_key=snap_filter,
            query=query,
        )
        self.timeline_rows.clear()
        old = self.timeline_tree.get_children()
        if old:
            self.timeline_tree.delete(*old)

        grouped = []
        by_date = {}
        for entry in logs:
            d = entry['date']
            if d not in by_date:
                by_date[d] = []
                grouped.append((d, by_date[d]))
            by_date[d].append(entry)

        for date_str, entries in grouped:
            day_iid = f'day:{date_str}'
            self.timeline_tree.insert('', 'end', iid=day_iid, text=_format_date_heading(date_str, len(entries)),
                                      open=True, tags=('date_group',))
            for entry in entries:
                iid = f'log:{entry["id"]}'
                self.timeline_rows[iid] = entry
                name = entry['video_name'] if entry['video_exists'] else f'[已移除] {entry["video_name"]}'
                pos = clock_text(entry['position'])
                tags = () if entry['video_exists'] and not entry['missing'] else ('removed',)
                self.timeline_tree.insert(
                    day_iid, 'end', iid=iid, text=f'  {entry["time"]}',
                    values=(name, pos, entry['note'] or '—', entry['source_name'] or '—'),
                    tags=tags,
                )

        self.tl_count_var.set(f'共 {len(logs):,} 条记录 · {len(grouped):,} 天')
        if logs:
            self.tl_empty.place_forget()
        else:
            self.tl_empty.place(relx=.5, rely=.48, anchor='center')
        self._on_timeline_select()

        # 2. Refresh Per-Video Annual Stats
        sort_map = {'按本年杯数': 'count', '按累计杯数': 'total', '按最近记录': 'recent'}
        stats = store.milk_video_stats(
            year=self.selected_year,
            month=self.selected_month,
            query=query,
            sort=sort_map.get(self.sort_var.get(), 'count'),
        )
        self.video_rows.clear()
        old_st = self.stats_tree.get_children()
        if old_st:
            self.stats_tree.delete(*old_st)
        for idx, row in enumerate(stats, start=1):
            iid = f'stat:{idx}'
            self.video_rows[iid] = row
            name = row['video_name'] if row['video_exists'] else f'[已移除] {row["video_name"]}'
            last_text = (row['last_recorded_at'] or '').replace('T', ' ')[:16]
            tags = []
            if idx % 2 == 0:
                tags.append('odd')
            if idx <= 3:
                tags.append('top')
            if not row['video_exists'] or row['missing']:
                tags.append('removed')
            self.stats_tree.insert(
                '', 'end', iid=iid,
                values=(
                    f'#{idx}',
                    name,
                    f'{row["year_count"]} 杯',
                    f'{row["total_count"]} 杯',
                    f'{row["days_count"]} 天',
                    last_text,
                    row['source_name'] or '—',
                ),
                tags=tuple(tags),
            )
        self.st_count_var.set(f'共 {len(stats):,} 个视频')
        if stats:
            self.st_empty.place_forget()
        else:
            self.st_empty.place(relx=.5, rely=.48, anchor='center')
        self._on_stats_select()

    def _selected_log(self):
        sel = self.timeline_tree.selection()
        return self.timeline_rows.get(sel[0]) if sel else None

    def _selected_stat(self):
        sel = self.stats_tree.selection()
        return self.video_rows.get(sel[0]) if sel else None

    def _on_timeline_select(self, _=None):
        entry = self._selected_log()
        has = entry is not None
        self.tl_play_btn.configure(state='normal' if (has and entry['video_exists']) else 'disabled')
        self.tl_note_btn.configure(state='normal' if has else 'disabled')
        self.tl_del_btn.configure(state='normal' if has else 'disabled')

    def _on_stats_select(self, _=None):
        row = self._selected_stat()
        has = row is not None
        self.st_play_btn.configure(state='normal' if (has and row['video_exists']) else 'disabled')
        self.st_timeline_btn.configure(state='normal' if has else 'disabled')
        self.st_add_btn.configure(state='normal' if (has and row['video_exists']) else 'disabled')

    def _on_timeline_double_click(self, event):
        iid = self.timeline_tree.identify_row(event.y)
        if iid in self.timeline_rows:
            self.timeline_tree.selection_set(iid)
            self._play_selected_log()

    def _play_selected_log(self, *, from_position=True):
        entry = self._selected_log()
        if not entry:
            return
        if not entry['video_exists'] or entry['video_id'] is None:
            messagebox.showinfo('视频已移除', '该视频已从资料库移除，仅保留历史牛奶记录。', parent=self.app.root)
            return
        start = entry['position'] if from_position else None
        self.app.open_video_by_id(entry['video_id'], start_at=start)

    def _edit_selected_log_note(self):
        entry = self._selected_log()
        if not entry:
            return
        dlg = MilkDialog(
            self.app.root,
            entry['video_name'],
            position=entry['position'],
            initial_note=entry['note'],
            title='编辑牛奶记录',
            confirm_text='保存修改',
            time_label=entry['recorded_at'].replace('T', ' '),
        )
        if dlg.result is None:
            return
        try:
            self.app.store.update_milk_log(entry['id'], note=dlg.result, recorded_at=dlg.recorded_at)
        except ValueError as exc:
            messagebox.showerror('保存失败', str(exc), parent=self.app.root)
            return
        self.refresh()
        self.app.notice('牛奶记录已更新。')

    def _delete_selected_log(self):
        entry = self._selected_log()
        if not entry:
            return
        when = entry['recorded_at'].replace('T', ' ')
        if not messagebox.askyesno(
            '删除牛奶记录',
            f'删除这条牛奶记录？\n\n时间：{when}\n视频：{entry["video_name"]}\n\n原视频文件不会受到任何影响。',
            parent=self.app.root,
        ):
            return
        self.app.store.delete_milk_log(entry['id'])
        self.app.refresh_milk_views()
        self.app.notice('已删除一条牛奶记录。')

    def _filter_to_video_entry(self, row):
        if row['video_id'] is not None:
            self.filter_video = {'video_id': row['video_id'], 'snapshot_key': None, 'label': row['video_name']}
        else:
            self.filter_video = {
                'video_id': None,
                'snapshot_key': (row['video_name'], row['source_name'], row['relative_path']),
                'label': row['video_name'],
            }
        self._update_filter_bar()
        self._refresh_tables()
        self.notebook.select(0)

    def _filter_top_video(self):
        if self._top_video:
            self._filter_to_video_entry(self._top_video)

    def _play_selected_stat(self):
        row = self._selected_stat()
        if not row or not row['video_exists'] or row['video_id'] is None:
            return
        self.app.open_video_by_id(row['video_id'])

    def _play_or_inspect_stat(self):
        row = self._selected_stat()
        if not row:
            return
        if row['video_exists'] and row['video_id'] is not None:
            self.app.open_video_by_id(row['video_id'])
        else:
            self._filter_to_video_entry(row)

    def _view_selected_stat_timeline(self):
        row = self._selected_stat()
        if row:
            self._filter_to_video_entry(row)

    def _add_milk_for_selected_stat(self):
        row = self._selected_stat()
        if row and row['video_exists'] and row['video_id'] is not None:
            self.app.record_milk_for_video(row['video_id'])

    def _popup_menu(self, menu, event):
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            if menu.winfo_ismapped():
                menu.bind('<Unmap>', lambda _: menu.after_idle(menu.destroy))
            else:
                menu.after_idle(menu.destroy)

    def _timeline_context_menu(self, event):
        iid = self.timeline_tree.identify_row(event.y)
        if iid not in self.timeline_rows:
            return
        self.timeline_tree.selection_set(iid)
        self._on_timeline_select()
        entry = self.timeline_rows[iid]
        menu = tk.Menu(self.app.root, tearoff=False)
        if entry['video_exists'] and entry['video_id'] is not None:
            menu.add_command(label=f'▶ 从 {clock_text(entry["position"])} 播放', command=lambda: self._play_selected_log(from_position=True))
            menu.add_command(label='▶ 从头 / 续播播放', command=lambda: self._play_selected_log(from_position=False))
            menu.add_command(label='📂 打开所在文件夹', command=lambda: self.app.open_video_by_id(entry['video_id'], folder=True))
            menu.add_separator()
        menu.add_command(label='📅 只看该视频的时间线', command=lambda: self._filter_to_video_entry(entry))
        menu.add_command(label='✎ 编辑备注…', command=self._edit_selected_log_note)
        menu.add_separator()
        menu.add_command(label='🗑 删除此条记录…', command=self._delete_selected_log)
        self._popup_menu(menu, event)

    def _stats_context_menu(self, event):
        iid = self.stats_tree.identify_row(event.y)
        if iid not in self.video_rows:
            return
        self.stats_tree.selection_set(iid)
        self._on_stats_select()
        row = self.video_rows[iid]
        menu = tk.Menu(self.app.root, tearoff=False)
        if row['video_exists'] and row['video_id'] is not None:
            menu.add_command(label='▶ 播放视频', command=self._play_selected_stat)
            menu.add_command(label='📂 打开所在文件夹', command=lambda: self.app.open_video_by_id(row['video_id'], folder=True))
            menu.add_command(label='🥛 为此视频记一杯…', command=self._add_milk_for_selected_stat)
            menu.add_separator()
        menu.add_command(label='📅 查看该视频时间线', command=self._view_selected_stat_timeline)
        self._popup_menu(menu, event)
