"""Temporary A–B playback loop bar styled for the Dark Cinema player; no media or catalog writes."""
import math
import tkinter as tk
from tkinter import ttk


def point_text(value):
    if value is None:
        return '--:--.---'
    millis = round(value * 1000)
    seconds, ms = divmod(millis, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    prefix = f'{hours}:' if hours else ''
    return f'{prefix}{minutes:02}:{seconds:02}.{ms:03}'


class LoopBar(ttk.Frame):
    def __init__(self, parent, player):
        super().__init__(parent, padding=(0, 8, 0, 0), style='Player.TFrame')
        self.player = player
        self.a = None
        self.b = None
        self.active = False
        self.label = tk.StringVar()
        ttk.Button(self, text='设为 A [', width=8, style='Player.TButton', takefocus=False,
                   command=lambda: self.set_point('a')).pack(side='left')
        ttk.Button(self, text='设为 B ]', width=8, style='Player.TButton', takefocus=False,
                   command=lambda: self.set_point('b')).pack(side='left', padx=5)
        self.toggle_button = ttk.Button(self, text='开始循环', width=9, style='Player.TButton', takefocus=False,
                                        command=self.toggle)
        self.toggle_button.pack(side='left')
        ttk.Button(self, text='清除', width=5, style='Player.TButton', takefocus=False,
                   command=self.clear).pack(side='left', padx=5)
        ttk.Label(self, textvariable=self.label, style='Player.DockMuted.TLabel').pack(side='right')
        self.refresh()

    def refresh(self):
        prefix = '🔁 循环中 · ' if self.active else 'A–B 片段 · '
        self.label.set(f'{prefix}A {point_text(self.a)} → B {point_text(self.b)}')
        self.toggle_button.configure(
            text='⏹ 停止循环' if self.active else '🔁 开始循环',
            style='Player.LoopActive.TButton' if self.active else 'Player.TButton',
            state='normal' if self.a is not None and self.b is not None else 'disabled',
        )
        sync = getattr(self.player, 'sync_seek_loop', None)
        if callable(sync):
            sync(self.a, self.b, self.active)

    def stop(self):
        if self.player.engine:
            self.player.engine.clear_loop()
        self.active = False
        self.refresh()

    def clear(self):
        try:
            self.stop()
            self.a = None
            self.b = None
            self.refresh()
        except RuntimeError as exc:
            self.player.status.set('清除循环失败：' + str(exc))

    def set_point(self, point):
        if not self.player.ready:
            self.player.status.set('视频加载完成后可设置循环区间')
            return
        value = self.player.position
        if not math.isfinite(value) or value < 0:
            return
        dur = getattr(self.player, 'duration', 0) or 0
        if point == 'b' and dur > 0.5 and value > dur - 0.15:
            value = max(0.0, dur - 0.15)
        if point == 'b' and (self.a is None or value <= self.a):
            self.player.status.set('先设置 A 点，再在更晚的位置设置 B 点')
            return
        try:
            self.stop()
            if point == 'a':
                self.a = value
                if self.b is not None and self.b <= self.a:
                    self.b = None
            else:
                self.b = value
            self.refresh()
            self.player.status.set(f'已设置 {point.upper()} 点（{point_text(value)}）；按 \\ 或点“开始循环”生效')
        except RuntimeError as exc:
            self.player.status.set('设置循环失败：' + str(exc))

    def toggle(self):
        if not self.player.ready or self.a is None or self.b is None:
            return
        try:
            if self.active:
                self.stop()
                self.player.status.set('已停止循环，保留 A—B 区间')
            else:
                self.player.engine.set_loop(self.a, self.b)
                self.player.send('seek', self.a, 'absolute+exact')
                self.player.send('set', 'pause', 'no')
                self.active = True
                self.refresh()
                self.player.status.set(f'🔁 正在循环 A ({point_text(self.a)}) → B ({point_text(self.b)})')
        except (ValueError, RuntimeError) as exc:
            self.player.status.set('启动循环失败：' + str(exc))
