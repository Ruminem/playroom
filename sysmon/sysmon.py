# SPDX-License-Identifier: Apache-2.0
"""작업 표시줄 오른쪽, 알림 영역 바로 왼쪽에 CPU·메모리 사용률을 띄운다. 메뉴에서 켜면 그 왼쪽에
디스크 활성 %·네트워크 받기/보내기 속도 두 줄을 더 띄운다(윈도우만).

  pythonw sysmon.py            띄우기 (창 없이 뒤에서 돎)
  python sysmon.py --toggle    떠 있으면 치우고, 없으면 띄움 (sysmon.bat 이 이걸 부름)
  python sysmon.py --stop      치우기
  python sysmon.py --check     자체 점검

기본 테마는 Slate. Windows는 1초마다 작업 표시줄 위치와 전체 화면 상태를 확인한다.
macOS는 같은 메뉴와 설정을 쓰고 메뉴 막대에는 한 줄로 표시한다.
"""

from collections import deque
import argparse
import ctypes
import json
import os
import queue
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
MAC = sys.platform == "darwin"
if MAC:  # 같은 이름의 맥판(overlay·tray·startup)이 앞에 잡히게
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "mac"))
    import cocoa
else:
    from ctypes import wintypes
    import taskbar
    from surface import Surface
import overlay
import startup
import sysmon_themes as ui
from tray import Tray, write_ico

PID_FILE = Path(tempfile.gettempdir()) / "playroom-sysmon.pid"
ICON_FILE = Path(tempfile.gettempdir()) / "playroom-sysmon.ico"
TRAY_CLASS = "PlayroomSysmonTray"
SURFACE_CLASS = "PlayroomSysmonSurface"
SETTINGS = (Path.home() / "Library" / "Application Support" if MAC else
            Path(os.environ.get("LOCALAPPDATA", Path.home()))) / "playroom" / "sysmon.json"

GAP = 8            # 알림 영역과 띄울 px
AUTOSTART, IO, EXIT = 50, 51, 99
RUN_NAME = "PlayroomSysmon"
# 메모리 표시 방식: id → (키, 메뉴 글)
MEM_MODES = {60: ("pct", "퍼센트 (MEM 22%)"), 61: ("gb", "용량 (MEM 14.2/63.9G)"), 62: ("both", "둘 다 (MEM 14.2/63.9G 22%)")}
MEM_KEYS = {key for key, _ in MEM_MODES.values()}
# Sysmon 전용 테마 목록
THEMES = ui.THEMES
THEME_KEYS = set(ui.BACKGROUNDS)
ICON_COLORS = {"g": "#63c74d", "y": "#feae34"}
ICON = (".......",
        ".....g.",
        ".....g.",
        "...g.g.",
        "...g.g.",
        ".y.g.g.",
        ".y.g.g.")

if MAC:
    mach = ctypes.CDLL("/usr/lib/libSystem.dylib")
    mach.mach_host_self.restype = ctypes.c_uint
    HOST = mach.mach_host_self()
    U32, U64 = ctypes.c_uint32, ctypes.c_uint64

    class VMStats(ctypes.Structure):  # <mach/vm_statistics.h> 의 vm_statistics64
        _fields_ = ([(n, U32) for n in ("free", "active", "inactive", "wire")] +
                    [(n, U64) for n in ("zero_fill", "reactivations", "pageins", "pageouts", "faults",
                                        "cow_faults", "lookups", "hits", "purges")] +
                    [(n, U32) for n in ("purgeable", "speculative")] +
                    [(n, U64) for n in ("decompressions", "compressions", "swapins", "swapouts")] +
                    [(n, U32) for n in ("compressor", "throttled", "external", "internal")] +
                    [("total_uncompressed_pages_in_compressor", U64)])

    _page = ctypes.c_size_t()
    mach.host_page_size(HOST, ctypes.byref(_page))
    PAGE = _page.value
    _total, _n = U64(), ctypes.c_size_t(8)
    mach.sysctlbyname(b"hw.memsize", ctypes.byref(_total), ctypes.byref(_n), None, 0)
    TOTAL = _total.value

    def cpu_times():
        """(쉰 틱, 전체 틱). host_statistics(HOST_CPU_LOAD_INFO) 의 사용자·시스템·쉼·nice 틱을 코어마다 더한 것.
        32비트라 몇십 일에 한 번 넘쳐 돌아가는데, 그 1초만 0 이나 엉뚱한 값이 뜨고 다음 초부터 맞음"""
        t, n = (U32 * 4)(), U32(4)
        mach.host_statistics(HOST, 3, t, ctypes.byref(n))
        return t[2], sum(t)

    def mac_used(vm):
        """활동 모니터의 '사용한 메모리' 쪽수: 앱 메모리(익명 − 지울 수 있는 것) + 와이어드 + 압축.
        파일 캐시는 안 넣음 — 넣으면(top 의 used) 거의 늘 꽉 차 보임"""
        return vm.internal - vm.purgeable + vm.wire + vm.compressor

    def vm_stats():
        vm, n = VMStats(), U32(ctypes.sizeof(VMStats) // 4)
        mach.host_statistics64(HOST, 4, ctypes.byref(vm), ctypes.byref(n))  # HOST_VM_INFO64
        return vm

    def memory():
        """(사용률 %, 쓰는 GB, 전체 GB)."""
        used = mac_used(vm_stats()) * PAGE
        gb = 1024 ** 3
        return round(100 * used / TOTAL), used / gb, TOTAL / gb
else:
    kernel32 = ctypes.windll.kernel32

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    def cpu_times():
        """(쉰 시간, 전체 시간). GetSystemTimes 의 커널 시간에는 쉰 시간이 들어 있다."""
        idle, kern, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
        v = lambda f: f.dwHighDateTime << 32 | f.dwLowDateTime
        return v(idle), v(kern) + v(user)

    def memory():
        """(사용률 %, 쓰는 GB, 전체 GB)."""
        m = MEMORYSTATUSEX(dwLength=ctypes.sizeof(MEMORYSTATUSEX))
        kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        gb = 1024 ** 3
        return m.dwMemoryLoad, (m.ullTotalPhys - m.ullAvailPhys) / gb, m.ullTotalPhys / gb

    pdh = ctypes.windll.pdh
    for _f in (pdh.PdhOpenQueryW, pdh.PdhAddEnglishCounterW, pdh.PdhCollectQueryData,
               pdh.PdhGetFormattedCounterArrayW, pdh.PdhCloseQuery):
        _f.restype = wintypes.DWORD
    pdh.PdhOpenQueryW.argtypes = (wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p))
    pdh.PdhAddEnglishCounterW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_size_t,
                                          ctypes.POINTER(ctypes.c_void_p))
    pdh.PdhCollectQueryData.argtypes = pdh.PdhCloseQuery.argtypes = (ctypes.c_void_p,)
    pdh.PdhGetFormattedCounterArrayW.argtypes = (ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                                 ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p)
    PDH_MORE_DATA = 0x800007D2
    PDH_FMT = 0x200 | 0x8000  # DOUBLE | NOCAP100 — 100 에서 자르지 않음. 디스크는 아래에서 직접 자름

    class PdhValue(ctypes.Structure):  # PDH_FMT_COUNTERVALUE. 공용체에서 double 만 씀
        _fields_ = [("status", wintypes.DWORD), ("value", ctypes.c_double)]

    class PdhItem(ctypes.Structure):  # PDH_FMT_COUNTERVALUE_ITEM_W
        _fields_ = [("name", ctypes.c_wchar_p), ("fmt", PdhValue)]

    def counter_items(counter):
        """와일드카드 카운터의 {인스턴스 이름: 값}. 값이 맞지 않은 인스턴스(상태가 VALID·NEW 가 아님)는 뺌"""
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        if pdh.PdhGetFormattedCounterArrayW(counter, PDH_FMT, size, count, None) != PDH_MORE_DATA:
            return {}
        buf = (ctypes.c_byte * size.value)()
        if pdh.PdhGetFormattedCounterArrayW(counter, PDH_FMT, size, count, buf):
            return {}
        items = ctypes.cast(buf, ctypes.POINTER(PdhItem))
        return {items[i].name: items[i].fmt.value for i in range(count.value) if items[i].fmt.status in (0, 1)}

    class IoMeter:
        """디스크 활성 %와 네트워크 받기·보내기 B/s 를 성능 카운터(PDH)로 읽음. 켰을 때만 만들고 끄면 닫음.
        영어 이름으로 더하므로(PdhAddEnglishCounterW) 한국어 윈도우에서도 됨. 비율 값이라 두 번째 수집부터 나옴"""
        PATHS = ("\\PhysicalDisk(*)\\% Idle Time", "\\Network Interface(*)\\Bytes Received/sec",
                 "\\Network Interface(*)\\Bytes Sent/sec")

        def __init__(self):
            self.query, self.counters = ctypes.c_void_p(), []
            if pdh.PdhOpenQueryW(None, 0, self.query):
                self.query = None
                return
            for path in self.PATHS:
                c = ctypes.c_void_p()
                if pdh.PdhAddEnglishCounterW(self.query, path, 0, c):
                    self.close()
                    return
                self.counters.append(c)
            pdh.PdhCollectQueryData(self.query)

        def read(self):
            """(디스크 %, 받기 B/s, 보내기 B/s). 못 읽은 것은 None"""
            if not self.query or pdh.PdhCollectQueryData(self.query):
                return None, None, None
            idle, recv, sent = (counter_items(c) for c in self.counters)
            return (busiest_disk(idle),) + busiest_net(recv, sent)

        def close(self):
            if self.query:
                pdh.PdhCloseQuery(self.query)
                self.query = None


def cpu_percent(prev, cur):
    total = cur[1] - prev[1]
    if total <= 0:
        return 0
    return max(0, min(100, round(100 * (1 - (cur[0] - prev[0]) / total))))


def busiest_disk(idle):
    """{디스크: 쉰 %} 에서 가장 바쁜 디스크의 활성 % (작업 관리자의 '활성 시간'). _Total 은 평균이라 뺌"""
    vals = [v for k, v in idle.items() if k != "_Total"]
    return round(max(0, min(100, 100 - min(vals)))) if vals else None


def busiest_net(recv, sent):
    """가장 바쁜 어댑터 하나의 (받기, 보내기) B/s. 다 더하지 않는 것은 Hyper-V 가상 스위치(vEthernet)가
    실제 어댑터와 같은 트래픽을 한 번 더 세기 때문"""
    names = recv.keys() & sent.keys()
    if not names:
        return None, None
    n = max(names, key=lambda k: recv[k] + sent[k])
    return recv[n], sent[n]


def rate_text(bps):
    """B/s → 4글자 안: '0K' · '8.5K' · '512K' · '1.2M' · '999M' · '2.4G'. 1024 단위"""
    if bps is None:
        return "--"
    v = bps / 1024
    for unit in "KMG":
        if v < 999.5 or unit == "G":
            if v < 0.05:
                return "0" + unit
            return ("%.1f" % v if v < 9.95 else "%d" % round(v)) + unit
        v /= 1024


def net_text(down, up):
    return "↓%s ↑%s" % (rate_text(down), rate_text(up))


def load_settings():
    """(메모리 모양, 테마, 디스크·네트워크를 보이는가). 파일이 없거나 이상하면 기본값. 맥은 디스크·네트워크가 없음"""
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        mode, theme, io = data.get("mem"), data.get("theme"), data.get("io")
    except (OSError, ValueError, AttributeError, RecursionError):
        mode = theme = io = None
    mode = mode if isinstance(mode, str) and mode in MEM_KEYS else "both"
    theme = theme if isinstance(theme, str) and theme in THEME_KEYS else ui.DEFAULT
    return mode, theme, io is True and not MAC


class Monitor:
    def __init__(self):
        spot = taskbar.spot()
        x, top, h = spot or (overlay.work_area()[2], overlay.work_area()[3], 48)
        # 왼쪽 IO 칸까지 예약하고 Surface.view로 표시 영역만 노출한다.
        self.w, self.h = ui.size(h, True)[0], h
        self.history = deque(maxlen=12)
        self.mode, self.theme, self.io_on = load_settings()
        self.io = IoMeter() if self.io_on else None
        self.surface = Surface(x - GAP - self.w, top, self.w, self.h, SURFACE_CLASS)
        self.on_top = MAC or overlay.on_top("sysmon")  # 런처의 '항상 위'. 맥은 런처가 없음
        if not self.on_top:
            self.surface.topmost(False)
        self.vis_w, self.vis_h = self.w, self.h
        self.commands = queue.Queue()
        write_ico(ICON_FILE, ICON, ICON_COLORS)
        self.tray = Tray(TRAY_CLASS, ICON_FILE, "CPU·메모리", self.menu, self.commands.put)
        self.shown, self.last_lines, self.where = None, None, None
        self.prev = cpu_times()

    def menu(self):
        items = [("메모리 표시", [(label, cid, key == self.mode) for cid, (key, label) in MEM_MODES.items()]),
                 ("테마", [(label, cid, key == self.theme) for cid, (key, label) in THEMES.items()])]
        if not MAC:
            items.append(("디스크·네트워크 보기", IO, self.io_on))
        return items + [("로그인 시 실행" if MAC else "Windows 시작 시 실행", AUTOSTART, startup.is_on(RUN_NAME, __file__)),
                        None,
                        ("끝내기", EXIT, False)]

    def update(self):
        cur = cpu_times()
        cpu, self.prev = cpu_percent(self.prev, cur), cur
        mem, used, total = memory()
        io = self.io.read() if self.io else None
        tip = "CPU %d%%\n메모리 %.1f / %.1f GB (%d%%)" % (cpu, used, total, mem)
        if io:
            tip += "\n디스크 %s · 받기 %s/s · 보내기 %s/s" % ("--" if io[0] is None else "%d%%" % io[0],
                                                        rate_text(io[1]), rate_text(io[2]))
        self.tray.set_tip(tip)
        self.history.append((cpu, mem))
        show = not taskbar.fullscreen_app()
        if show != self.shown:
            self.shown = show
            self.surface.show(show)
        if not show:
            return
        extra = (io[0], net_text(io[1], io[2])) if io else None
        lines = (self.theme, self.mode, tuple(self.history), used, total, extra)
        if lines != self.last_lines:
            frame = ui.windows(self.theme, self.h, self.mode, self.history, used, total, extra)
            self.vis_w, self.vis_h = ui.paint(self.surface, frame)
            self.last_lines = lines
        spot = taskbar.spot()
        if spot and (spot[:2], self.vis_w, self.vis_h) != self.where:  # 트레이 아이콘이 늘거나 줄거나 폭이 바뀌면 따라감
            self.where = spot[:2], self.vis_w, self.vis_h
            # 창을 상자 높이에 꼭 맞춤 — weather 가 창 윗변을 상자 윗변으로 보고 그 위에 눈을 얹음
            sy = (self.h - self.vis_h) // 2
            self.surface.view(spot[0] - GAP - self.vis_w, spot[1] + sy, self.w - self.vis_w, self.vis_w, sy, self.vis_h)
        self.surface.present()
        if self.on_top:
            self.surface.topmost()  # 작업 표시줄을 누르면 그쪽이 앞으로 오므로 1초마다 다시 올라옴

    def run(self):
        next_update = 0.0
        while True:
            self.surface.pump()
            try:
                cid = self.commands.get_nowait()
                if cid == AUTOSTART:
                    startup.toggle(RUN_NAME, __file__)
                elif cid in MEM_MODES or cid in THEMES or cid == IO:
                    self.mode = MEM_MODES[cid][0] if cid in MEM_MODES else self.mode
                    self.theme = THEMES[cid][0] if cid in THEMES else self.theme
                    if cid == IO:
                        self.io_on = not self.io_on
                        if self.io:
                            self.io.close()
                        self.io = IoMeter() if self.io_on else None
                    next_update, self.last_lines = 0.0, None  # 바로 다시 그림
                    try:
                        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
                        SETTINGS.write_text(json.dumps({"mem": self.mode, "theme": self.theme, "io": self.io_on}),
                                            encoding="utf-8")
                    except OSError:
                        pass  # 못 남기면 다음에 기본값으로 뜰 뿐
                elif cid in (None, EXIT):
                    if self.tray.item if MAC else self.tray.hwnd:
                        self.tray.close()  # 아이콘을 지우고 나면 None 이 다시 옴
                        continue
                    break
            except queue.Empty:
                pass
            now = time.monotonic()
            if now >= next_update:
                next_update = now + 1
                self.update()
            # 커서가 올라오면 흐려져 밑의 작업 표시줄 단추가 보임. 맥 메뉴 막대 단추는 안 가리므로 없음
            if not MAC and self.shown and self.surface.fade(self.surface.hovered()):
                self.surface.present()
            time.sleep(0.1)
        self.surface.close()


class MacMonitor(Monitor):
    """맥판. 메뉴 막대 NSStatusItem에 한 줄짜리 테마를 그린다.
    메뉴·설정·명령 처리는 Monitor 것을 그대로 쓰고, 재는 것과 그리는 것만 다르다."""

    def __init__(self):
        self.mode, self.theme, self.io_on = load_settings()  # 맥은 io_on 이 늘 False
        self.io = None
        self.history = deque(maxlen=12)
        self.commands = queue.Queue()
        write_ico(ICON_FILE, ICON, ICON_COLORS)
        self.tray = Tray(TRAY_CLASS, ICON_FILE, "CPU·메모리", self.menu, self.commands.put)
        self.button = cocoa.send(self.tray.item, "button")
        self.surface = types.SimpleNamespace(pump=cocoa.pump, close=lambda: None)  # run() 이 부르는 둘
        self.backing = max(1, round(cocoa.send(cocoa.send(cocoa.cls("NSScreen"), "mainScreen"), "backingScaleFactor",
                                               restype=ctypes.c_double)))
        self.last_lines = None
        self.prev = cpu_times()

    def run(self):
        cocoa.while_tracking(self.update, 1.0)  # 메뉴를 연 동안엔 run() 의 루프가 멈추므로 그동안 숫자를 갱신
        super().run()

    def update(self):
        cur = cpu_times()
        cpu, self.prev = cpu_percent(self.prev, cur), cur
        mem, used, total = memory()
        self.history.append((cpu, mem))
        key = (self.theme, self.mode, tuple(self.history), used, total)
        if key == self.last_lines:
            return
        self.last_lines = key
        pool = cocoa.pool()
        try:
            self.tray.set_tip("CPU %d%%\n메모리 %.1f / %.1f GB (%d%%)" % (cpu, used, total, mem))
            self.show_theme(ui.compact(self.theme, self.backing, self.mode, self.history, used, total))
        finally:
            cocoa.drain(pool)

    def show_theme(self, buf):
        send = cocoa.send
        px = buf.pixels
        px[0::4], px[2::4] = px[2::4], px[0::4]  # BGRA → RGBA (알파를 곱한 그대로)
        rep = send(send(cocoa.cls("NSBitmapImageRep"), "alloc"),
                   "initWithBitmapDataPlanes:pixelsWide:pixelsHigh:bitsPerSample:samplesPerPixel:hasAlpha:isPlanar:"
                   "colorSpaceName:bytesPerRow:bitsPerPixel:", None, buf.w, buf.h, 8, 4, True, False,
                   cocoa.nsstring("NSDeviceRGBColorSpace"), buf.w * 4, 32,
                   argtypes=(ctypes.c_void_p, ctypes.c_long, ctypes.c_long, ctypes.c_long, ctypes.c_long,
                             ctypes.c_bool, ctypes.c_bool, ctypes.c_void_p, ctypes.c_long, ctypes.c_long))
        ctypes.memmove(send(rep, "bitmapData"), bytes(px), len(px))
        img = send(send(cocoa.cls("NSImage"), "alloc"), "initWithSize:", cocoa.Size(buf.w / self.backing, buf.h / self.backing), argtypes=(cocoa.Size,))
        send(img, "addRepresentation:", rep, restype=None, argtypes=(ctypes.c_void_p,))
        send(self.button, "setTitle:", cocoa.nsstring(""), restype=None, argtypes=(ctypes.c_void_p,))
        send(self.button, "setImage:", img, restype=None, argtypes=(ctypes.c_void_p,))
        send(rep, "release", restype=None)
        send(img, "release", restype=None)


def check_themes():
    assert [name for _, name in THEMES.values()] == ["Slate", "Folio", "Orbit", "Trace", "Index", "Relay"]
    assert list(ui.BACKGROUNDS) == ["slate", "folio", "orbit", "trace", "index", "relay"]
    assert [ui.level(n) for n in (70, 71, 90, 91)] == [0, 1, 1, 2]
    for theme in THEME_KEYS:
        for mode in MEM_KEYS:
            for h in (40, 48, 60, 72, 96):
                for io in (None, (None, net_text(None, None)), (100, net_text(999*1024**2, 0))):
                    for v in (0, 100):
                        history = [(v, v)] * 12
                        c = ui.windows(theme, h, mode, history, v*1.28, 128, io)
                        assert (c.w, c.h) == ui.size(h, io is not None)
                        assert len(c.pixels) == c.w*c.h*4 and c.h <= h
                        assert all(0 <= x < x+w <= 220 + (112 if io else 0) for x, _, w, *_ in c.labels)
                        if mode == "gb" and theme == "index":
                            # 용량 문자열이 놓이는 영역에는 수직 눈금이 없어야 한다.
                            x = round((c.offset+144)*c.scale)
                            y = round(23*c.scale)
                            start = (y*c.w+x)*4
                            assert c.pixels[start:start+4] == c.color(c.bg)
                        assert sum(t.endswith("%") for _, _, _, t, *_ in c.labels if t != "LOAD  /  %") == (
                            1 + (mode != "gb") + (io is not None and io[0] is not None))
            for backing in (1, 2, 3):
                a, b = [ui.compact(theme, backing, mode, [(v, v)], v*1.28, 128) for v in (0, 100)]
                assert a.w == b.w and a.h == b.h == 22*backing
                assert len(a.pixels) == len(b.pixels) == a.w*a.h*4


def check():
    assert cpu_percent((100, 1000), (150, 1100)) == 50
    assert cpu_percent((100, 1000), (200, 1100)) == 0, "다 쉬었으면 0"
    assert cpu_percent((100, 1000), (100, 1100)) == 100, "하나도 안 쉬었으면 100"
    assert cpu_percent((100, 1000), (100, 1000)) == 0, "시간이 안 흘렀으면 0"
    a = cpu_times()
    time.sleep(0.2)
    assert 0 <= cpu_percent(a, cpu_times()) <= 100
    mem, used, total = memory()
    assert 0 < mem <= 100 and 0 < used < total
    assert set(MEM_KEYS) == {"pct", "gb", "both"} and len(MEM_MODES) == 3, "메뉴 id 가 겹치지 않음"
    if MAC:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout  # 같은 값을 다른 길로 셈
        v = {k.strip('" '): int(n) for k, n in (ln.rstrip(".").rsplit(":", 1) for ln in out.splitlines()[1:])}
        vm = vm_stats()
        for field, name in (("internal", "Anonymous pages"), ("purgeable", "Pages purgeable"), ("wire", "Pages wired down"),
                            ("compressor", "Pages occupied by compressor")):  # 구조체 칸이 밀리면 여기서 걸림
            assert abs(getattr(vm, field) - v[name]) <= max(200, v[name] * 0.03), (field, getattr(vm, field), v[name])
        pages = v["Anonymous pages"] - v["Pages purgeable"] + v["Pages wired down"] + v["Pages occupied by compressor"]
        assert abs(mem - 100 * pages * PAGE / TOTAL) < 3, ("vm_stat 과 맞아야 함", mem, 100 * pages * PAGE / TOTAL)
        vm.internal, vm.purgeable, vm.wire, vm.compressor, vm.external = 100, 10, 20, 30, 1000
        assert mac_used(vm) == 140, "앱(익명 − 지울 수 있는 것) + 와이어드 + 압축, 파일 캐시는 뺌"
        bar = cocoa.send(cocoa.send(cocoa.cls("NSStatusBar"), "systemStatusBar"), "thickness", restype=ctypes.c_double)
        assert ui.compact("slate", 2, "both", [(5, 22)], 14.2, 63.9).h / 2 <= bar
    else:
        surf = Surface(-1000, -1000, 400, 48, "PlayroomSysmonCheck")
        for theme in THEME_KEYS:
            frame = ui.windows(theme, 48, "both", [(54, 22)], 14.4, 63.9, (95, net_text(1024, 1024)))
            assert ui.paint(surf, frame) == (332, 37)
            assert sum(surf.pixels[3::4]) == 332 * 37 * 255
            assert bytes(surf.pixels[(5*400+68)*4:(5*400+69)*4]) == frame.color(frame.bg)
        x, y = surf.cursor()  # 창 왼쪽 위를 커서 자리로 옮기면 올라온 것, 1px 더 가면 아님
        surf.move(-1000 + x, -1000 + y)
        assert surf.hovered(), "커서가 창 왼쪽 위 칸에 있음"
        surf.move(-1000 + x + 1, -1000 + y)
        assert not surf.hovered(), "커서가 창 왼쪽 밖"
        assert surf.fade(True) and not surf.fade(True) and surf.fade(False), "흐려짐은 바뀔 때만 True"
        surf.show(False)
        assert taskbar.window_left("PlayroomSysmonCheck") == taskbar.rect_of(surf.hwnd)[0], "숨은 sysmon 자리도 HUD 가 앎"
        surf.close()
        assert ctypes.sizeof(PdhItem) == 24, "PDH_FMT_COUNTERVALUE_ITEM_W 는 이름 포인터 + 8 맞춤 값 16"
        meter = IoMeter()
        assert meter.query, "성능 카운터를 못 엶"
        time.sleep(1.1)  # 비율 값이라 두 번째 수집이 1초쯤 뒤여야 맞음
        disk, down, up = meter.read()
        meter.close()
        assert disk is not None and 0 <= disk <= 100, ("디스크 활성 %", disk)
        assert down is not None and down >= 0 and up >= 0, ("네트워크 B/s", down, up)
    assert [rate_text(b) for b in (None, 0, 40, 8.5 * 1024, 512 * 1024, 999.4 * 1024, 999.6 * 1024, 1.2 * 1024 ** 2,
                                    999 * 1024 ** 2, 2.4 * 1024 ** 3)] == \
        ["--", "0K", "0K", "8.5K", "512K", "999K", "1.0M", "1.2M", "999M", "2.4G"]
    assert busiest_disk({"_Total": 10.0, "0 C:": 70.0, "1 D:": 20.0}) == 80, "가장 덜 쉰 디스크, _Total 은 뺌"
    assert busiest_disk({"0 C:": 101.5}) == 0 and busiest_disk({"_Total": 3.0}) is None
    assert busiest_net({"wifi": 100.0, "vEthernet": 90.0, "eth": 5.0}, {"wifi": 10.0, "vEthernet": 9.0, "eth": 1.0}) == \
        (100.0, 10.0), "가장 바쁜 어댑터 하나만 — 가상 스위치 몫을 더하지 않음"
    assert busiest_net({"a": 1.0}, {}) == (None, None)
    assert net_text(1.5 * 1024 ** 2, 300) == "↓1.5M ↑0.3K"
    real = globals()["SETTINGS"]
    temp = tempfile.TemporaryDirectory()
    try:  # 디스크·네트워크는 true 일 때만 켜지고 맥에서는 늘 꺼짐
        globals()["SETTINGS"] = Path(temp.name) / "s.json"
        for raw, io in (('{"io": true}', not MAC), ('{"io": 1}', False), ('{}', False), ("깨짐", False)):
            SETTINGS.write_text(raw, encoding="utf-8")
            assert load_settings()[2] == io, (raw, load_settings())
        for key in ("text", "pixel", "classic", "gameboy", "neon", "amber", "ocean", "paper", "unknown", [], None, *THEME_KEYS):
            SETTINGS.write_text(json.dumps({"theme": key, "mem": "gb", "io": True}), encoding="utf-8")
            expected = key if isinstance(key, str) and key in THEME_KEYS else "slate"
            assert load_settings() == ("gb", expected, not MAC)
        SETTINGS.write_text("{}", encoding="utf-8")
        assert load_settings() == ("both", "slate", False)
    finally:
        globals()["SETTINGS"] = real
        temp.cleanup()
    check_themes()
    print("자체 점검 통과")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stop", action="store_true", help="떠 있는 것을 치움")
    ap.add_argument("--toggle", action="store_true", help="떠 있으면 치우고, 없으면 띄움")
    ap.add_argument("--check", action="store_true", help="자체 점검")
    ap.add_argument("--check-release", metavar="DIRECTORY", help="isolated Windows release verification")
    args = ap.parse_args()
    if args.check_release:
        import release_check
        release_check.run(sys.modules[__name__], args.check_release)
        return
    if args.check:
        check()
        return
    if args.stop:
        print("치움" if overlay.stop(PID_FILE, TRAY_CLASS) else "떠 있는 것이 없음")
        return
    if MAC and overlay.running_pid(PID_FILE) is not None:  # 맥은 소스로만 돌아 갈아 끼울 exe 가 없음
        if args.toggle:
            overlay.stop(PID_FILE, TRAY_CLASS)
        return
    if not MAC and overlay.already_running(PID_FILE, TRAY_CLASS, __file__, args.toggle):
        return
    if args.toggle and Path(sys.executable).name.lower() == "python.exe":
        # sysmon.bat 에서 콘솔 창이 남지 않게 pythonw 로 다시 띄움
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if pythonw.exists():
            subprocess.Popen([str(pythonw), str(Path(__file__).resolve())], close_fds=True)
            return
    if args.toggle and MAC:
        # 터미널을 닫아도 안 꺼지게 떼어서 다시 띄움
        subprocess.Popen([sys.executable, str(Path(__file__).resolve())], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    if not MAC:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # 배율 높은 화면에서 흐려지지 않게
        except (AttributeError, OSError):
            pass
        startup.follow(RUN_NAME, __file__)
    overlay.claim(PID_FILE, __file__)
    try:
        (MacMonitor if MAC else Monitor)().run()
    finally:
        if overlay.running_pid(PID_FILE) == os.getpid():
            PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
