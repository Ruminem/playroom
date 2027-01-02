# SPDX-License-Identifier: Apache-2.0
"""Sysmon 전용 테마. 좌표는 Windows 220×37 기준, 메뉴 막대는 한 줄로 그린다."""
import ctypes
import math
from functools import lru_cache

from pixelfont import text_pixels, text_width

BACKGROUNDS = dict(slate=0x171E26, folio=0xF6F2E9, orbit=0x082D2E,
                   trace=0x182042, index=0xFAF6ED, relay=0x271F26)
DEFAULT = "slate"
THEMES = {70+i: (key, key.title()) for i, key in enumerate(BACKGROUNDS)}
IO_WIDTH = 112


def level(value):
    return 2 if value > 90 else 1 if value > 70 else 0


def size(height, io):
    h = min(height, max(1, round(height * 37 / 48)))
    return round((220 + IO_WIDTH * bool(io)) * h / 37), h


def capacity(used, total):
    return f"{used:.1f}/{total:.1f}"


class Canvas:
    def __init__(self, theme, width, height, scale):
        self.theme, self.w, self.h, self.scale = theme, width, height, scale
        self.bg = BACKGROUNDS[theme]
        self.light = theme in ("folio", "index")
        self.fg, self.sub = (0x1D262A, 0x465258) if self.light else (0xF6FAFF, 0xC3D1DE)
        self.pixels = bytearray(self.color(self.bg) * (width * height))
        self.offset = 0
        self.labels = []

    @staticmethod
    def color(rgb):
        return (rgb | 0xFF000000).to_bytes(4, "little")

    def ink(self, i, value):
        normal = {"relay": (0xFFD580, 0xF5B9DA), "trace": (0x7DDFFF, 0xDCB1FF)}
        accent = self.fg if self.light else normal.get(self.theme, (0x79E3D4, 0xAFC2FF))[i]
        return (accent, 0x914500 if self.light else 0xFFCA63,
                0xAA1234 if self.light else 0xFF919B)[level(value)]

    def rect(self, x, y, w, h, rgb):
        if w <= 0 or h <= 0:
            return
        s = self.scale
        x += self.offset
        left, top = round(x*s), round(y*s)
        right = min(self.w, max(left+1, round((x+w)*s)))
        bottom = min(self.h, max(top+1, round((y+h)*s)))
        row = self.color(rgb) * (right-left)
        for line in range(top, bottom):
            start = (line*self.w + left)*4
            self.pixels[start:start+len(row)] = row

    def text(self, x, y, width, value, color, font=12, right=False, face="Segoe UI"):
        self.labels.append((x+self.offset, y, width, value, color, font, right, face))

    def warning(self, x, y, value, color):
        for j in range(level(value)):
            self.rect(x+j*3, y-5, 2, 6, color)
            self.rect(x+j*3, y+2, 2, 2, color)

    def ring(self, x, y, radius, value, color):
        # 배율에 따라 원이 끊기지 않도록 실제 픽셀 좌표로 찍는다.
        r = radius*self.scale
        for dx, dy, percent in ring_points(r):
            start = 4*((round(y*self.scale)+dy)*self.w + round((x+self.offset)*self.scale)+dx)
            self.pixels[start:start+4] = self.color(color if percent < value else 0x436162)

    def graph(self, x, y, history, color, bars=False):
        previous = None
        for j, value in enumerate(history):
            at = x + (12-len(history)+j)*(6 if bars else 5)
            h = round(value/10)
            if bars:
                self.rect(at, y+4-h, 3, h+1, color)
            else:
                if previous is not None:
                    steps = max(5, abs(previous-h))*math.ceil(self.scale)
                    for t in range(steps):
                        f = t/steps
                        self.rect(at-5+5*f, y+5-previous+(previous-h)*f, 1, 1.4, color)
                self.rect(at, y+5-h, 1, 1.4, color)
            previous = h


@lru_cache(maxsize=8)
def ring_points(radius):
    r = math.ceil(radius)
    return [(x, y, math.atan2(x, -y)*50/math.pi % 100)
            for x in range(-r, r+1) for y in range(-r, r+1)
            if .77*radius <= math.hypot(x, y) <= radius]


def windows(theme, height, mode, history, used, total, io=None):
    w, h = size(height, io is not None)
    c = Canvas(theme, w, h, h/37)
    if io is not None:
        disk, net = io
        c.text(7, 10, 40, "DSK", c.sub)
        c.text(48, 10, 53, "--" if disk is None else f"{disk}%", c.ink(0, disk or 0), 13, True)
        c.warning(42, 10, disk or 0, c.ink(0, disk or 0))
        c.text(6, 27, 97, net, c.fg, 12, True, "Consolas")
        c.rect(108, 5, 1, 27, c.sub)
        c.offset = IO_WIDTH

    cap = capacity(used, total)
    if theme == "index":
        c.rect(0, 0, 104 if mode == "pct" else 82, 37, 0xFFB463)
    if theme in ("orbit", "folio"):
        c.rect(104 if mode == "pct" else 82, 6, 1, 25, 0x356161 if theme == "orbit" else 0xC4BEB3)
    for i, label in enumerate(("CPU", "MEM")):
        v, y = history[-1][i], 10+17*i
        ink = c.ink(i, v)
        pct = "" if i and mode == "gb" else f"{v}%"
        amount = i and mode != "pct"
        samples = [pair[i] for pair in history]
        if theme == "slate":
            c.text(8, y, 31, label, c.sub, 11)
            width = 45 if mode == "both" else 88 if mode == "gb" else 119
            c.rect(42, y-2, width, 4, 0x394553)
            c.rect(42, y-2, round(width*v/100), 4, ink)
            c.warning(46+width, y, v, ink)
            if pct:
                c.text(53+width, y, 39, pct, c.fg, 13, True)
            if amount:
                left = 140
                c.text(left, y, 214-left, cap+" GB", c.sub, 11, True)
            elif not i and mode == "both":
                c.graph(145, y, samples, 0x93BDBD, True)
        elif theme in ("folio", "orbit", "index"):
            x = 7 + i*(103 if mode == "pct" else 82)
            if theme == "orbit":
                c.ring(x+12, 18, 13, v, ink)
                c.warning(x+10, 18, v, ink)
                x += 30
            else:
                c.warning(x+27, 10, v, c.fg if theme == "index" else ink)
            c.text(x, 9, 29, label, c.sub if theme != "index" else c.fg, 10)
            if pct:
                c.text(x, 24, 45 if theme != "orbit" else 44, pct,
                       ink if theme == "folio" else c.fg, 17 if theme != "orbit" else 14,
                       face="Consolas" if theme == "index" else "Segoe UI")
            if theme == "index" and pct:
                for j in range(8):
                    c.rect(x+53, 29-3*j, 13, 2, ink if j < round(v*.08) else (0xD8D4CA if i else 0xDA9550))
            if amount and not pct:
                c.text(x, 24, 213-x, cap+" GB", c.fg, 13)
            elif amount and theme == "index":
                c.text(158, 10, 56, cap.split("/")[0], c.fg, 14, True)
                c.text(158, 26, 56, "/"+cap.split("/")[1]+" GB", c.sub, 11, True)
            elif amount:
                c.text(164, 9, 50, "GB", c.sub, 10, True)
                c.text(163 if theme == "orbit" else 139, 24, 51 if theme == "orbit" else 75,
                       cap, c.fg, 12, True)
        elif theme == "trace":
            c.text(7, y, 29, label, ink, 11)
            if pct:
                c.text(36, y, 37, pct, c.fg, 13, True)
            c.warning(75 if pct else 41, y, v, ink)
            c.graph(85, y, samples, ink)
            if amount:
                c.text(143, y, 72, cap+" GB", c.fg, 11, True)
            else:
                c.text(147, y, 67, f"{len(samples)} SEC", c.sub, 10, True)
        else:
            c.text(7, y, 24, label, ink, 13, face="Consolas")
            c.warning(32, y, v, ink)
            count = 33 if mode == "pct" else 13
            for j in range(count):
                c.rect(41+4*j, y-4, 2, 9, ink if j < round(v*count/100) else 0x594752)
            if pct:
                c.text(43+4*count, y, 36, pct, c.fg, 13, True, "Consolas")
            if amount:
                c.text(133 if pct else 99, y, 81 if pct else 115, cap+" GB", c.fg, 12, True, "Consolas")
            elif not i and mode != "pct":
                c.text(134, y, 80, "LOAD  /  %", c.sub, 12, True, "Consolas")
    return c



def paint(surface, canvas):
    """한 DIB에 배경과 GDI 글자를 합성한 뒤 그린 영역만 불투명하게 만든다."""
    from ctypes import wintypes
    from taskbar import gdi32, user32

    w, h, s = canvas.w, canvas.h, canvas.scale
    x, y = surface.w-w, (surface.h-h)//2
    assert x >= 0 and y >= 0
    surface.clear()
    dc = surface.hdc
    for line in range(h):
        start = ((line+y)*surface.w+x)*4
        surface.pixels[start:start+w*4] = canvas.pixels[line*w*4:(line+1)*w*4]
    gdi32.SetBkMode(dc, 1)
    extent = wintypes.SIZE()
    for left, center, width, value, rgb, font, right, face in canvas.labels:
        bounds = wintypes.RECT(x+round(left*s), y+round((center-9)*s),
                               x+round((left+width)*s), y+round((center+9)*s))
        gdi32.SetTextColor(dc, int.from_bytes(rgb.to_bytes(3, "big"), "little"))
        for height in range(round(font*s), 0, -1):
            weight = 400 if font <= 11 else 600
            handle = gdi32.CreateFontW(-height, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, face)
            if not handle:
                raise ctypes.WinError()
            old = gdi32.SelectObject(dc, handle)
            try:
                gdi32.GetTextExtentPoint32W(dc, value, len(value), ctypes.byref(extent))
                if extent.cx <= bounds.right-bounds.left and extent.cy <= bounds.bottom-bounds.top:
                    user32.DrawTextW(dc, value, -1, ctypes.byref(bounds), 0x24 | (2 if right else 0))
                    break
            finally:
                gdi32.SelectObject(dc, old)
                gdi32.DeleteObject(handle)
    gdi32.GdiFlush()
    for line in range(y, y+h):
        start = (line*surface.w+x)*4
        surface.pixels[start+3:start+w*4:4] = b"\xff"*w
    return w, h


def compact(theme, backing, mode, history, used, total):
    """22pt 메뉴 막대 전용. 전체 용량으로 폭을 예약하고 수치는 오른쪽 정렬."""
    scale = 2*backing
    digits = len(capacity(total, total))+1
    count = {"pct": 4, "gb": digits, "both": digits+5}[mode]
    width = 51+4*count
    c = Canvas(theme, width*scale, 11*scale, scale)
    if theme == "index":
        c.rect(0, 0, 33, 11, 0xFFB463)
    for i, label in enumerate(("CPU", "MEM")):
        x = 2+33*i
        v = history[-1][i]
        ink = c.ink(i, v)
        value = f"{v}%"
        if i and mode != "pct":
            value = (value+" " if mode == "both" else "") + capacity(used, total)+"G"
        end = width-2 if i else 32
        for dx, dy in text_pixels(label):
            c.rect(x+dx, 3+dy, 1, 1, ink)
        for dx, dy in text_pixels(value):
            c.rect(end-text_width(value)+dx, 3+dy, 1, 1, c.fg)
        if theme == "trace":
            for t, pair in enumerate(history):
                c.rect(x+2*t, 10-pair[i]/75, 2, .7, ink)
        elif theme == "relay":
            for t in range(round(v/10)):
                c.rect(x+t*3, 9, 2, 1, ink)
        elif theme == "orbit":
            c.ring(x+13, 5, 1.8, v, ink)
        elif theme != "folio":
            c.rect(x, 9, round((end-x)*v/100), 1, ink)
        for j in range(level(v)):
            c.rect(x+3*j, 1, 2, 1, ink)
    return c

