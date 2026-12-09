"""QQ 音乐金币任务桌面控制台（Google Material You 风格 · 高分屏自适应）。"""
from __future__ import annotations

import logging
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from browse_coins import BASE, BUNDLE_BASE, Runner
from control import RunControl, Stopped
from qqmusic_adb import Phone, _rapid_ocr


def _adb_exe() -> str:
    for root in (BASE, BUNDLE_BASE):
        candidate = root / 'tools/platform-tools/adb.exe'
        if candidate.exists():
            return str(candidate)
    return str(BASE / 'tools/platform-tools/adb.exe')

# Google Material 3 (Material You) 浅色表层与语义色
G = {
    'canvas': '#F8FAFD',
    'rail': '#EDF2FA',
    'card': '#FFFFFF',
    'surface_tint': '#F1F4F9',
    'outline': '#DDE3EA',
    'ink': '#1F1F1F',
    'sub': '#444746',
    'muted': '#5F6368',
    'blue': '#1A73E8',
    'blue_hover': '#1557B0',
    'blue_tonal': '#D3E3FD',
    'blue_tonal_hover': '#C2D7FA',
    'blue_ink': '#041E49',
    'blue_soft': '#E8F0FE',
    'green': '#1E8E3E',
    'green_soft': '#E6F4EA',
    'green_ink': '#0D652D',
    'gold': '#F9AB00',
    'gold_rim': '#FDE293',
    'gold_dark': '#B06000',
    'yellow_soft': '#FEF7E0',
    'red': '#D93025',
    'red_soft': '#FCE8E6',
    'red_hover': '#FAD2CF',
    'red_ink': '#A50E0E',
    'purple': '#8430CE',
    'purple_soft': '#F3E8FD',
    'disabled_bg': '#E3E7ED',
    'disabled_fg': '#9AA0A6',
}

BODY = 'Microsoft YaHei UI'
NUM_FONT = 'Segoe UI Variable Display'
MONO = 'Consolas'


def _draw_rounded_rect(canvas: tk.Canvas, x1, y1, x2, y2, r, **kw):
    """在 Canvas 上绘制平滑圆角矩形。"""
    r = min(r, max(2, (x2 - x1) / 2), max(2, (y2 - y1) / 2))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=32, **kw)


class RoundedCard(tk.Canvas):
    """Material 3 自适应圆角卡片：内容卡片自动撑高永不截字，扩展卡片随窗口缩放。"""

    def __init__(self, parent, radius=18, bg=G['card'], outline=G['outline'],
                 pad=(18, 14), expand_body=False):
        super().__init__(parent, bg=parent.cget('bg'), highlightthickness=0, bd=0)
        self._radius = radius
        self._card_bg = bg
        self._outline = outline
        self._pad = pad
        self._expand_body = expand_body
        self._last_size = (0, 0)
        self.body = tk.Frame(self, bg=bg)
        self._win = self.create_window(pad[0], pad[1], window=self.body, anchor='nw')
        self.bind('<Configure>', self._on_resize)
        if not expand_body:
            self.body.bind('<Configure>', self._fit_height)

    def _fit_height(self, _event=None):
        req_h = self.body.winfo_reqheight() + self._pad[1] * 2 + 2
        if abs(int(self.cget('height') or 0) - req_h) > 1:
            self.configure(height=req_h)

    def _on_resize(self, event):
        w, h = event.width, event.height
        if w < 10 or h < 10 or (w, h) == self._last_size:
            return
        self._last_size = (w, h)
        self.delete('card_bg')
        _draw_rounded_rect(self, 1, 1, w - 1, h - 1, self._radius,
                           fill=self._card_bg, outline=self._outline,
                           width=1, tags='card_bg')
        self.tag_lower('card_bg')
        inner_w = max(10, w - self._pad[0] * 2)
        self.coords(self._win, self._pad[0], self._pad[1])
        if self._expand_body:
            inner_h = max(10, h - self._pad[1] * 2)
            self.itemconfigure(self._win, width=inner_w, height=inner_h)
        else:
            self.itemconfigure(self._win, width=inner_w)


class PillButton(tk.Canvas):
    """Material 3 全圆角胶囊按钮（支持高分屏缩放、悬停与禁用态）。"""

    def __init__(self, parent, text, command, bg, fg, hover_bg=None,
                 outline=None, width=148, height=44, font=(BODY, 11, 'bold')):
        super().__init__(parent, width=width, height=height, bg=parent.cget('bg'),
                         highlightthickness=0, bd=0, cursor='hand2')
        self._text = text
        self._command = command
        self._bg = bg
        self._fg = fg
        self._hover_bg = hover_bg or bg
        self._outline = outline
        self._font = font
        self._state = 'normal'
        self._hovered = False
        self._redraw()
        self.bind('<Enter>', self._on_enter)
        self.bind('<Leave>', self._on_leave)
        self.bind('<Button-1>', self._on_click)

    def _redraw(self):
        self.delete('all')
        w = int(self.cget('width'))
        h = int(self.cget('height'))
        if self._state == 'disabled':
            fill, fg, out = G['disabled_bg'], G['disabled_fg'], G['disabled_bg']
            super().configure(cursor='arrow')
        else:
            fill = self._hover_bg if self._hovered else self._bg
            fg = self._fg
            out = self._outline or fill
            super().configure(cursor='hand2')
        _draw_rounded_rect(self, 1, 1, w - 1, h - 1, h // 2,
                           fill=fill, outline=out, width=1)
        self.create_text(w // 2, h // 2, text=self._text, fill=fg, font=self._font)

    def _on_enter(self, _event):
        if self._state != 'disabled':
            self._hovered = True
            self._redraw()

    def _on_leave(self, _event):
        if self._hovered:
            self._hovered = False
            self._redraw()

    def _on_click(self, _event):
        if self._state != 'disabled' and self._command:
            self._command()

    def configure(self, cnf=None, **kw):
        changed = False
        if 'text' in kw:
            self._text = kw.pop('text')
            changed = True
        if 'state' in kw:
            self._state = kw.pop('state')
            if self._state == 'disabled':
                self._hovered = False
            changed = True
        if kw or cnf:
            super().configure(cnf, **kw)
        if changed:
            self._redraw()

    config = configure


class StatusChip(tk.Canvas):
    """Material 3 状态胶囊。"""

    def __init__(self, parent, scale=1.0, text='待开始',
                 bg=G['surface_tint'], fg=G['sub'], dot=G['muted']):
        self._scale = scale
        h = round(34 * scale)
        super().__init__(parent, width=round(112 * scale), height=h,
                         bg=parent.cget('bg'), highlightthickness=0, bd=0)
        self._text = text
        self._bg = bg
        self._fg = fg
        self._dot = dot
        self._redraw()

    def set(self, text, bg, fg, dot):
        self._text, self._bg, self._fg, self._dot = text, bg, fg, dot
        self._redraw()

    def _redraw(self):
        self.delete('all')
        s = self._scale
        h = int(self.cget('height'))
        w = round((48 + len(self._text) * 16) * s)
        super().configure(width=w)
        _draw_rounded_rect(self, 1, 1, w - 1, h - 1, h // 2,
                           fill=self._bg, outline=self._bg, width=1)
        cy = h // 2
        r = max(4, round(4.5 * s))
        cx = round(18 * s)
        self.create_oval(cx - r, cy - r, cx + r, cy + r, fill=self._dot, outline='')
        self.create_text(round(32 * s), cy, text=self._text, anchor='w',
                         fill=self._fg, font=(BODY, 10, 'bold'))


class QueueLog(logging.Handler):
    def __init__(self, events: queue.Queue):
        super().__init__()
        self.events = events

    def emit(self, record: logging.LogRecord):
        self.events.put(('log', record.getMessage()))


class App(tk.Tk):
    def __init__(self):
        try:
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except (AttributeError, OSError):
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
        super().__init__()
        # 先隐藏窗口待全部组件绘制完成再显示，避免打开/切回时闪黑屏。
        self.withdraw()
        self._scale = max(1.0, min(2.25, self.winfo_fpixels('1i') / 96.0))
        self.title('Coin Desk · QQ 音乐金币任务台')
        win_w = min(self.winfo_screenwidth() - 80, self.s(1180))
        win_h = min(self.winfo_screenheight() - 90, self.s(780))
        self.geometry(f'{win_w}x{win_h}')
        self.minsize(self.s(960), self.s(660))
        self.configure(bg=G['canvas'])

        self.events: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.control: RunControl | None = None
        self.closing = False
        self.output: Path | None = None
        self.state = 'idle'
        self.started = 0.0

        self._rounds_done = 0
        self._coins_earned = 0
        self._latest_balance: int | None = None
        self._log_lines = 0
        self._pulse_pos = 0

        self.protocol('WM_DELETE_WINDOW', self.close_window)
        self.build()
        self.refresh_devices()
        self.update_idletasks()
        self.deiconify()
        # 窗口秒开后 2 秒后台静默预热 RapidOCR DirectML，兼顾秒开与零冷启动等待。
        self.after(2000, lambda: threading.Thread(target=self._prewarm_ocr, daemon=True).start())
        self.after(100, self.poll)

    def s(self, px: float) -> int:
        """将逻辑像素按当前 Windows DPI 缩放为真实像素。"""
        return max(1, round(px * self._scale))

    def _prewarm_ocr(self):
        try:
            _rapid_ocr()
        except Exception:
            pass

    def label(self, parent, text, size=10, color='ink', bold=False, **kwargs):
        weight = 'bold' if bold else 'normal'
        return tk.Label(parent, text=text, font=(BODY, size, weight),
                        fg=G.get(color, color), bg=parent['bg'], **kwargs)

    def _draw_gold_coin_logo(self, parent):
        """纯金色金币徽标（带柔和光环与高光边）。"""
        sz = self.s(44)
        c = tk.Canvas(parent, width=sz, height=sz, bg=parent.cget('bg'),
                      highlightthickness=0, bd=0)
        pad = self.s(2)
        inner = self.s(6)
        c.create_oval(pad, pad, sz - pad, sz - pad,
                      fill=G['gold'], outline=G['gold_rim'], width=self.s(2.5))
        c.create_oval(inner, inner, sz - inner, sz - inner,
                      fill='#FFBA1A', outline='#FFE8A3', width=1)
        c.create_text(sz // 2, sz // 2, text='¥',
                      font=(BODY, 16, 'bold'), fill='#FFFFFF')
        return c

    def build(self):
        s = self.s
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('TSpinbox', font=(BODY, 10), padding=s(5),
                        fieldbackground=G['surface_tint'],
                        bordercolor=G['outline'], lightcolor=G['outline'],
                        darkcolor=G['outline'], foreground=G['ink'])
        style.configure('M3.TCombobox', font=(BODY, 10), padding=s(6),
                        fieldbackground=G['surface_tint'], background=G['card'],
                        bordercolor=G['outline'], lightcolor=G['outline'],
                        darkcolor=G['outline'], foreground=G['ink'],
                        arrowcolor=G['sub'])
        style.map('M3.TCombobox',
                  fieldbackground=[('readonly', G['surface_tint'])],
                  foreground=[('readonly', G['ink'])])
        style.configure('M3.Vertical.TScrollbar',
                        background='#CBD5E1', troughcolor=G['surface_tint'],
                        bordercolor=G['surface_tint'], arrowcolor=G['sub'])

        shell = tk.Frame(self, bg=G['canvas'])
        shell.pack(fill='both', expand=True)

        # ── 左侧 Material 3 浅蓝导航与配置栏 ──────────────────────────────
        rail_w = s(312)
        rail = tk.Frame(shell, bg=G['rail'], width=rail_w)
        rail.pack(side='left', fill='y')
        rail.pack_propagate(False)

        # 品牌头（金色金币 Logo）
        brand = tk.Frame(rail, bg=G['rail'])
        brand.pack(fill='x', padx=s(20), pady=(s(22), s(16)))
        self._draw_gold_coin_logo(brand).pack(side='left')
        btxt = tk.Frame(brand, bg=G['rail'])
        btxt.pack(side='left', padx=(s(12), 0))
        tk.Label(btxt, text='Coin Desk', font=(NUM_FONT, 16, 'bold'),
                 fg=G['ink'], bg=G['rail']).pack(anchor='w')
        tk.Label(btxt, text='QQ 音乐金币任务台', font=(BODY, 10),
                 fg=G['sub'], bg=G['rail']).pack(anchor='w')

        # 卡片 1：目标设备
        dev_card = RoundedCard(rail, radius=s(16), bg=G['card'], outline=G['outline'],
                               pad=(s(14), s(12)))
        dev_card.pack(fill='x', padx=s(16), pady=(0, s(12)))
        dhead = tk.Frame(dev_card.body, bg=G['card'])
        dhead.pack(fill='x', pady=(0, s(8)))
        self.label(dhead, '运行设备', 10, 'ink', bold=True).pack(side='left')
        tk.Button(dhead, text='↻ 刷新', command=self.refresh_devices,
                  font=(BODY, 9, 'bold'), fg=G['blue'], bg=G['card'],
                  activebackground=G['card'], activeforeground=G['blue_hover'],
                  relief='flat', bd=0, cursor='hand2').pack(side='right')
        self.device_var = tk.StringVar(value='自动选择（优先模拟器）')
        self.device_combo = ttk.Combobox(dev_card.body, textvariable=self.device_var,
                                         state='readonly', style='M3.TCombobox')
        self.device_combo.pack(fill='x')

        # 卡片 2：运行限制（放进左侧栏，消除闲置空白）
        lim_card = RoundedCard(rail, radius=s(16), bg=G['card'], outline=G['outline'],
                               pad=(s(14), s(12)))
        lim_card.pack(fill='x', padx=s(16), pady=(0, s(12)))
        self.label(lim_card.body, '运行限制（不勾选则持续运行）', 9, 'muted', bold=True).pack(
            anchor='w', pady=(0, s(8)))
        chk_style = {
            'bg': G['card'], 'fg': G['ink'], 'activebackground': G['card'],
            'activeforeground': G['ink'], 'selectcolor': G['card'],
            'font': (BODY, 10), 'bd': 0, 'highlightthickness': 0, 'cursor': 'hand2',
        }
        r1 = tk.Frame(lim_card.body, bg=G['card'])
        r1.pack(fill='x', pady=(0, s(8)))
        self.limit_rounds = tk.BooleanVar(value=False)
        self.round_check = tk.Checkbutton(r1, text='限制奖励次数',
                                          variable=self.limit_rounds,
                                          command=self.toggle_limits, **chk_style)
        self.round_check.pack(side='left')
        self.rounds = tk.StringVar(value='10')
        self.round_box = ttk.Spinbox(r1, from_=1, to=20, width=5,
                                     textvariable=self.rounds, state='disabled')
        self.round_box.pack(side='right')

        r2 = tk.Frame(lim_card.body, bg=G['card'])
        r2.pack(fill='x')
        self.limit_minutes = tk.BooleanVar(value=False)
        self.minute_check = tk.Checkbutton(r2, text='限制时长(分)',
                                           variable=self.limit_minutes,
                                           command=self.toggle_limits, **chk_style)
        self.minute_check.pack(side='left')
        self.minutes = tk.StringVar(value='180')
        self.minute_box = ttk.Spinbox(r2, from_=1, to=180, width=5,
                                      textvariable=self.minutes, state='disabled')
        self.minute_box.pack(side='right')

        # 卡片 3：任务编排顺序
        flow_card = RoundedCard(rail, radius=s(16), bg=G['card'], outline=G['outline'],
                                pad=(s(14), s(12)))
        flow_card.pack(fill='x', padx=s(16), pady=(0, s(12)))
        self.label(flow_card.body, '执行优先级', 10, 'ink', bold=True).pack(
            anchor='w', pady=(0, s(10)))
        flow_items = [
            ('1', '看视频领金币', '优先执行，做完自动换类', G['blue_tonal'], G['blue_ink']),
            ('2', '追加浏览奖励', '弹出浏览再领立即续刷', G['yellow_soft'], G['gold_dark']),
            ('3', '扫屏补领任务', '主类耗尽后补领剩余项', G['green_soft'], G['green_ink']),
        ]
        dot_sz = s(24)
        for idx, (num, title, sub, bbg, bfg) in enumerate(flow_items):
            row = tk.Frame(flow_card.body, bg=G['card'])
            row.pack(fill='x', pady=(0, 0 if idx == 2 else s(10)))
            dot = tk.Canvas(row, width=dot_sz, height=dot_sz, bg=G['card'],
                            highlightthickness=0, bd=0)
            dot.pack(side='left', anchor='n', pady=(s(2), 0))
            dot.create_oval(1, 1, dot_sz - 1, dot_sz - 1, fill=bbg, outline='')
            dot.create_text(dot_sz // 2, dot_sz // 2, text=num,
                            font=(NUM_FONT, 9, 'bold'), fill=bfg)
            txt = tk.Frame(row, bg=G['card'])
            txt.pack(side='left', padx=(s(10), 0), fill='x', expand=True)
            self.label(txt, title, 10, 'ink', bold=True).pack(anchor='w')
            self.label(txt, sub, 9, 'muted').pack(anchor='w', pady=(s(1), 0))

        # 底部安全卫士卡片
        shield = RoundedCard(rail, radius=s(16), bg=G['green_soft'], outline='#CEEAD6',
                             pad=(s(14), s(12)))
        shield.pack(side='bottom', fill='x', padx=s(16), pady=(0, s(18)))
        self.label(shield.body, '✓  安全白名单已开启', 10, 'green_ink', bold=True).pack(anchor='w')
        self.label(shield.body, '仅执行浏览与领奖；跳过下载、安装、开通和支付；遇验证立即停下。',
                   9, 'green_ink', wraplength=s(248), justify='left').pack(anchor='w', pady=(s(5), 0))

        # ── 右侧主工作区 ──────────────────────────────────────────────────
        right = tk.Frame(shell, bg=G['canvas'])
        right.pack(side='left', fill='both', expand=True, padx=s(24), pady=s(20))

        # 顶部 App Bar
        topbar = tk.Frame(right, bg=G['canvas'])
        topbar.pack(fill='x', pady=(0, s(14)))
        self.label(topbar, '控制台', 17, 'ink', bold=True).pack(side='left')
        self.engine_chip = tk.Label(topbar, text='RapidOCR · GPU',
                                    font=(BODY, 9, 'bold'),
                                    fg=G['blue_ink'], bg=G['blue_soft'],
                                    padx=s(10), pady=s(4))
        self.engine_chip.pack(side='left', padx=(s(12), 0))
        self.status_chip = StatusChip(topbar, scale=self._scale)
        self.status_chip.pack(side='right')
        self.badge = self.status_chip

        # 4 个 KPI 指标卡（大数字 + 清晰标签）
        kpi_row = tk.Frame(right, bg=G['canvas'])
        kpi_row.pack(fill='x', pady=(0, s(14)))
        for col in range(4):
            kpi_row.columnconfigure(col, weight=1, uniform='kpi')

        ic_sz = s(28)

        def make_kpi(col, title, default_val, glyph, tint_bg, tint_fg):
            card = RoundedCard(kpi_row, radius=s(18), bg=G['card'], outline=G['outline'],
                               pad=(s(16), s(14)))
            card.grid(row=0, column=col, sticky='nsew',
                      padx=(0 if col == 0 else s(10), 0))
            hdr = tk.Frame(card.body, bg=G['card'])
            hdr.pack(fill='x')
            ic = tk.Canvas(hdr, width=ic_sz, height=ic_sz, bg=G['card'],
                           highlightthickness=0, bd=0)
            ic.pack(side='left')
            ic.create_oval(1, 1, ic_sz - 1, ic_sz - 1, fill=tint_bg, outline='')
            ic.create_text(ic_sz // 2, ic_sz // 2, text=glyph,
                           font=(BODY, 11, 'bold'), fill=tint_fg)
            self.label(hdr, title, 9, 'muted', bold=True).pack(side='left', padx=(s(8), 0))
            val = tk.Label(card.body, text=default_val,
                           font=(NUM_FONT, 20, 'bold'), fg=G['ink'], bg=G['card'])
            val.pack(anchor='w', pady=(s(8), 0))
            return val

        self.kpi_rounds = make_kpi(0, '已完成轮数', '0 轮', '◎', G['blue_soft'], G['blue'])
        self.kpi_coins = make_kpi(1, '本次确认金币', '+0', '¥', G['yellow_soft'], G['gold_dark'])
        self.kpi_balance = make_kpi(2, '当前页面余额', '--', '◈', G['green_soft'], G['green'])
        self.kpi_elapsed = make_kpi(3, '已运行时长', '00:00:00', '◷', G['purple_soft'], G['purple'])

        # 当前状态 + 操作按钮合并在一张高信息密度 Hero 卡里（紧凑高效、绝不截字）
        hero = RoundedCard(right, radius=s(20), bg=G['card'], outline=G['outline'],
                           pad=(s(22), s(18)))
        hero.pack(fill='x', pady=(0, s(14)))
        htop = tk.Frame(hero.body, bg=G['card'])
        htop.pack(fill='x')
        self.label(htop, '当前状态', 10, 'muted', bold=True).pack(side='left')
        self.count = self.label(htop, '已确认 0 次奖励', 10, 'blue', bold=True)
        self.count.pack(side='right')

        self.step = self.label(hero.body, '准备就绪，等待开始', 18, 'ink', bold=True,
                               anchor='w', justify='left', wraplength=s(760))
        self.step.pack(fill='x', pady=(s(8), s(6)))
        self.hint = self.label(hero.body, '打开雷电模拟器并停在 QQ 音乐「福利」金币中心，确认无验证弹窗后点击开始挂机。',
                               10, 'muted', anchor='w', justify='left', wraplength=s(760))
        self.hint.pack(fill='x')

        self.pulse_bar = tk.Canvas(hero.body, height=s(4), bg=G['surface_tint'],
                                   highlightthickness=0, bd=0)
        self.pulse_bar.pack(fill='x', pady=(s(12), s(14)))

        actions = tk.Frame(hero.body, bg=G['card'])
        actions.pack(fill='x')
        btn_h = s(42)
        self.start_button = PillButton(
            actions, '▶  开始挂机', self.start,
            bg=G['blue'], fg='#FFFFFF', hover_bg=G['blue_hover'],
            width=s(146), height=btn_h, font=(BODY, 11, 'bold'))
        self.start_button.pack(side='left', padx=(0, s(10)))
        self.pause_button = PillButton(
            actions, '暂停', self.pause,
            bg=G['blue_tonal'], fg=G['blue_ink'], hover_bg=G['blue_tonal_hover'],
            width=s(104), height=btn_h, font=(BODY, 11, 'bold'))
        self.pause_button.pack(side='left', padx=(0, s(10)))
        self.stop_button = PillButton(
            actions, '结束', self.stop,
            bg=G['red_soft'], fg=G['red_ink'], hover_bg=G['red_hover'],
            width=s(104), height=btn_h, font=(BODY, 11, 'bold'))
        self.stop_button.pack(side='left')
        self.pause_button.configure(state='disabled')
        self.stop_button.configure(state='disabled')

        self.label(actions, '暂停保留进度 · 结束保持当前页面', 9, 'muted').pack(side='right')

        # 实时执行日志卡片
        log_card = RoundedCard(right, radius=s(20), bg=G['card'], outline=G['outline'],
                               pad=(s(18), s(14)), expand_body=True)
        log_card.pack(fill='both', expand=True)

        lhead = tk.Frame(log_card.body, bg=G['card'])
        lhead.pack(fill='x', pady=(0, s(10)))
        self.label(lhead, '实时执行日志', 11, 'ink', bold=True).pack(side='left')
        self.log_count_lbl = tk.Label(lhead, text='0 条', font=(BODY, 9),
                                      fg=G['sub'], bg=G['surface_tint'],
                                      padx=s(8), pady=s(2))
        self.log_count_lbl.pack(side='left', padx=(s(8), 0))
        tk.Button(lhead, text='打开记录文件夹 ↗', command=self.open_output,
                  bg=G['card'], fg=G['blue'], activebackground=G['card'],
                  activeforeground=G['blue_hover'], relief='flat', bd=0,
                  font=(BODY, 10, 'bold'), cursor='hand2').pack(side='right')
        tk.Button(lhead, text='清空', command=self.clear_log,
                  bg=G['card'], fg=G['muted'], activebackground=G['card'],
                  relief='flat', bd=0, font=(BODY, 10), cursor='hand2').pack(
                      side='right', padx=(0, s(16)))

        log_wrap = tk.Frame(log_card.body, bg=G['surface_tint'], padx=2, pady=2)
        log_wrap.pack(fill='both', expand=True)
        self.log = tk.Text(log_wrap, font=(MONO, 10), bg=G['surface_tint'], fg=G['ink'],
                           relief='flat', bd=0, padx=s(14), pady=s(10), wrap='word',
                           state='disabled', spacing1=s(3), spacing3=s(3))
        scroll = ttk.Scrollbar(log_wrap, command=self.log.yview,
                               style='M3.Vertical.TScrollbar')
        scroll.pack(side='right', fill='y')
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(fill='both', expand=True)

        self.log.tag_configure('time', foreground=G['muted'])
        self.log.tag_configure('normal', foreground=G['ink'])
        self.log.tag_configure('reward', foreground=G['gold_dark'], font=(MONO, 10, 'bold'))
        self.log.tag_configure('good', foreground=G['green_ink'])
        self.log.tag_configure('warn', foreground='#C26401')
        self.log.tag_configure('err', foreground=G['red_ink'])

        right.bind('<Configure>', lambda e: (
            self.step.configure(wraplength=max(s(300), e.width - s(92))),
            self.hint.configure(wraplength=max(s(300), e.width - s(92))),
        ))
        self.append('准备就绪。开始前请确认模拟器停在 QQ 音乐「福利」金币中心且无验证弹窗。')

    def refresh_devices(self):
        adb = _adb_exe()
        devices = []
        try:
            out = subprocess.check_output(
                [adb, 'devices'], timeout=5,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            ).decode(errors='replace')
            for line in out.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == 'device':
                    devices.append(parts[0])
        except Exception:
            pass
        choices = ['自动选择（优先模拟器）'] + devices
        self.device_combo['values'] = choices
        if self.device_var.get() not in choices:
            self.device_var.set(choices[0])

    def _selected_serial(self) -> str | None:
        val = self.device_var.get()
        return None if not val or val.startswith('自动选择') else val

    def clear_log(self):
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')
        self._log_lines = 0
        self.log_count_lbl.configure(text='0 条')

    def append(self, text: str):
        tag = 'normal'
        if '轮完成：' in text or '本轮已到账' in text or ('金币' in text and '恭喜' in text):
            tag = 'reward'
        elif '已回到金币中心' in text or '设备已连接' in text or '已完成' in text:
            tag = 'good'
        elif any(k in text for k in ('中断', '未确认', '重试', '等待加载', '尚未')):
            tag = 'warn'
        elif any(k in text for k in ('失败', '错误', '停止', '不在前台')):
            tag = 'err'

        self.log.configure(state='normal')
        self.log.insert('end', time.strftime('%H:%M:%S') + '  ', 'time')
        self.log.insert('end', text + '\n', tag)
        self.log.see('end')
        self.log.configure(state='disabled')
        self._log_lines += 1
        self.log_count_lbl.configure(text=f'{self._log_lines} 条')

    def _update_metrics_from_log(self, value: str):
        m_round = re.search(r'第\s*(\d+)\s*轮完成：页面显示奖励\s*(\d+)\s*金币', value)
        if m_round:
            self._rounds_done += 1
            self._coins_earned += int(m_round.group(2))
            self.count.configure(text=f'已确认 {self._rounds_done} 次奖励')
            self.kpi_rounds.configure(text=f'{self._rounds_done} 轮')
            self.kpi_coins.configure(text=f'+{self._coins_earned:,}')
            return
        m_bal = re.search(r'余额显示\s*(\d+)→(\d+)，本轮已到账', value)
        if m_bal:
            before, after = int(m_bal.group(1)), int(m_bal.group(2))
            self._rounds_done += 1
            if after > before:
                self._coins_earned += (after - before)
            self._latest_balance = after
            self.count.configure(text=f'已确认 {self._rounds_done} 次奖励')
            self.kpi_rounds.configure(text=f'{self._rounds_done} 轮')
            self.kpi_coins.configure(text=f'+{self._coins_earned:,}')
            self.kpi_balance.configure(text=f'{after:,}')
            return
        m_inc = re.search(r'余额显示增加到\s*(\d+)', value)
        if m_inc:
            self._latest_balance = int(m_inc.group(1))
            self.kpi_balance.configure(text=f'{self._latest_balance:,}')
        m_dev = re.search(r'设备已连接：(\S+)', value)
        if m_dev:
            self.engine_chip.configure(text=f'已连接 · {m_dev.group(1).rstrip("，")}')

    def set_state(self, state: str):
        self.state = state
        palette = {
            'idle': ('待开始', G['surface_tint'], G['sub'], G['muted']),
            'running': ('运行中', G['green_soft'], G['green_ink'], G['green']),
            'pausing': ('正在暂停', G['yellow_soft'], G['gold_dark'], G['gold']),
            'paused': ('已暂停', G['yellow_soft'], G['gold_dark'], G['gold']),
            'stopping': ('正在结束', G['red_soft'], G['red_ink'], G['red']),
            'done': ('已完成', G['green_soft'], G['green_ink'], G['green']),
            'stopped': ('已结束', G['surface_tint'], G['sub'], G['muted']),
            'error': ('需要处理', G['red_soft'], G['red_ink'], G['red']),
        }
        self.status_chip.set(*palette[state])
        active = state in ('running', 'pausing', 'paused', 'stopping')
        self.start_button.configure(state='disabled' if active else 'normal')
        self.device_combo.configure(state='disabled' if active else 'readonly')
        self.toggle_limits()
        self.pause_button.configure(
            text='▶ 继续' if state == 'paused' else '暂停',
            state='normal' if state in ('running', 'paused') else 'disabled',
        )
        self.stop_button.configure(
            state='normal' if state in ('running', 'pausing', 'paused') else 'disabled'
        )
        if state != 'running':
            self.pulse_bar.delete('all')

    def toggle_limits(self):
        active = self.state in ('running', 'pausing', 'paused', 'stopping')
        for check in (self.round_check, self.minute_check):
            check.configure(state='disabled' if active else 'normal')
        self.round_box.configure(
            state='normal' if self.limit_rounds.get() and not active else 'disabled')
        self.minute_box.configure(
            state='normal' if self.limit_minutes.get() and not active else 'disabled')

    def start(self):
        if self.worker and self.worker.is_alive():
            return
        try:
            rounds = int(self.rounds.get()) if self.limit_rounds.get() else None
            minutes = int(self.minutes.get()) if self.limit_minutes.get() else None
        except ValueError:
            messagebox.showerror('检查运行设置', '请填写有效的数字。')
            return
        if rounds is not None and not 1 <= rounds <= 20:
            messagebox.showerror('检查运行设置', '奖励次数应为 1–20。')
            return
        if minutes is not None and not 1 <= minutes <= 180:
            messagebox.showerror('检查运行设置', '运行时间应为 1–180 分钟。')
            return

        self._rounds_done = 0
        self._coins_earned = 0
        self._latest_balance = None
        self.started = time.monotonic()
        self.kpi_rounds.configure(text='0 轮')
        self.kpi_coins.configure(text='+0')
        self.kpi_balance.configure(text='--')
        self.kpi_elapsed.configure(text='00:00:00')

        self.control = RunControl(lambda st: self.events.put(('state', st)))
        self.output = BASE / 'artifacts' / time.strftime('gui-%Y%m%d-%H%M%S')
        self.output.mkdir(parents=True, exist_ok=True)
        self.set_state('running')
        self.count.configure(text='已确认 0 次奖励')
        self.step.configure(text='正在连接设备并准备识别...')
        self.hint.configure(text='运行中请保持设备亮屏，避免手动切换页面。')
        self.worker = threading.Thread(
            target=self.execute, args=(rounds, minutes), daemon=True)
        self.worker.start()

    def execute(self, rounds, minutes):
        handler = QueueLog(self.events)
        file_handler = logging.FileHandler(self.output / 'run.log', encoding='utf-8')
        file_handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(handler)
        root.addHandler(file_handler)
        try:
            import importlib
            import browse_coins
            if getattr(sys, 'frozen', False):
                current_runner = browse_coins.Runner
            else:
                current_runner = importlib.reload(browse_coins).Runner
            logging.info('已加载最新执行脚本（RapidOCR DirectML + 快速弹窗处理）')
            logging.info('运行限制：%s，%s',
                         '奖励不限' if rounds is None else f'最多 {rounds} 次奖励',
                         '时间不限' if minutes is None else f'最长 {minutes} 分钟')
            phone = Phone(_adb_exe(), self._selected_serial(), 'ocr')
            phone.control = self.control
            phone.connect()
            logging.info('设备已连接：%s，读取金币中心', phone.serial)
            runner = current_runner(phone, rounds, minutes, self.output,
                                    control=self.control)
            runner.run()
            self.events.put(('finish', ('done', '本次运行已完成')))
        except Stopped:
            self.events.put(('finish', ('stopped', '已结束，设备保持在当前页面')))
        except Exception as exc:
            logging.error('%s', exc)
            self.events.put(('finish', ('error', str(exc))))
        finally:
            root.removeHandler(handler)
            root.removeHandler(file_handler)
            file_handler.close()

    def pause(self):
        if self.state == 'running':
            self.control.pause()
            self.set_state('pausing')
            self.hint.configure(text='等待当前命令结束后暂停，不再发送新的手机操作。')
        elif self.state == 'paused':
            self.control.resume()
            self.set_state('running')
            self.hint.configure(text='已继续执行。')

    def stop(self):
        if self.control:
            self.control.stop()
            self.set_state('stopping')
            self.hint.configure(text='正在结束；当前命令返回后停止，不会自动返回或继续点击。')

    def open_output(self):
        path = self.output or BASE / 'artifacts'
        path.mkdir(exist_ok=True)
        os.startfile(str(path))

    def close_window(self):
        if self.worker and self.worker.is_alive():
            self.closing = True
            self.stop()
        else:
            self.destroy()

    def _tick_visuals(self):
        if self.state == 'running' and self.started:
            sec = int(time.monotonic() - self.started)
            h, rem = divmod(sec, 3600)
            m, s_sec = divmod(rem, 60)
            self.kpi_elapsed.configure(text=f'{h:02d}:{m:02d}:{s_sec:02d}')
            w = self.pulse_bar.winfo_width()
            bar_h = int(self.pulse_bar.cget('height'))
            if w > 40:
                seg = max(self.s(90), w // 4)
                self._pulse_pos = (self._pulse_pos + self.s(16)) % (w + seg)
                x1 = self._pulse_pos - seg
                self.pulse_bar.delete('all')
                _draw_rounded_rect(self.pulse_bar, x1, 0, x1 + seg, bar_h,
                                   bar_h // 2, fill=G['blue'], outline='')

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'log':
                    self.append(value)
                    self.step.configure(text=value)
                    self._update_metrics_from_log(value)
                elif kind == 'state' and self.state != 'stopping':
                    self.set_state(value)
                elif kind == 'finish':
                    self.set_state(value[0])
                    self.step.configure(text=value[1])
                    self.append(value[1])
                    self.hint.configure(text='可查看执行记录，确认设备页面后再次开始。')
        except queue.Empty:
            pass
        self._tick_visuals()
        if self.closing and (not self.worker or not self.worker.is_alive()):
            self.destroy()
            return
        self.after(100, self.poll)


if __name__ == '__main__':
    App().mainloop()
