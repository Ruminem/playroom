# SPDX-License-Identifier: Apache-2.0
"""Off-screen Windows release verification through the actual packaged entry point."""
import binascii
import ctypes as c
import hashlib
import json
from pathlib import Path
import struct
import tempfile
from unittest.mock import Mock, patch
import zlib


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind+data))


def save_png(path, rows):
    w, h = len(rows[0])//4, len(rows)
    raw = bytearray()
    for row in rows:
        assert len(row) == w*4
        px = bytearray(row)
        px[0::4], px[2::4] = px[2::4], px[0::4]
        raw.append(0)
        raw.extend(px)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" +
                     chunk(b"IHDR", struct.pack(">2I5B",w,h,8,6,0,0,0)) +
                     chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND",b""))


def run(m, destination):
    import surface
    from pixelfont import PALETTES
    ui = m.ui
    assert not m.MAC
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    m.check_themes()
    g = surface.gdi32

    class Offscreen:
        """Real GDI DIB, no window or screen capture."""
        def __init__(self,w,h):
            self.w,self.h=w,h
            info=surface.BITMAPINFOHEADER(40,w,-h,1,32,0,0,0,0,0,0)
            self.bits=c.c_void_p()
            self.hdc=g.CreateCompatibleDC(None)
            assert self.hdc
            self.bmp=g.CreateDIBSection(self.hdc,c.byref(info),0,c.byref(self.bits),None,0)
            assert self.bmp and self.bits.value
            self.old=g.SelectObject(self.hdc,self.bmp)
            assert self.old
            self.pixels=memoryview((c.c_ubyte*(w*h*4)).from_address(self.bits.value)).cast("B")

        def clear(self):
            c.memset(self.bits,0,len(self.pixels))

        def close(self):
            g.SelectObject(self.hdc,self.old)
            g.DeleteObject(self.bmp)
            g.DeleteDC(self.hdc)

    history=list(zip([4,28,70,71,90,91,98,100,63,32,0,54],
                     [9,34,71,70,90,96,92,100,85,51,0,22]))
    count = 0
    for h in (48,60,72,96):
        sur=Offscreen(ui.size(h,True)[0],h)
        rows=[]
        try:
            for theme in ui.BACKGROUNDS:
                line=[b""]*h
                for mode,v,io in (("both",54,None),("both",100,(95,"↓999M ↑999M")),
                                  ("pct",91,None),("gb",0,None)):
                    fr=ui.windows(theme,h,mode,history if v==54 else [(v,v)],
                                  14.4 if v==54 else v*1.28,63.9 if v==54 else 128,io)
                    w,hh=ui.paint(sur,fr)
                    assert (w,hh)==ui.size(h,io is not None)
                    assert sum(sur.pixels[3::4])==w*hh*255
                    assert len(set(bytes(sur.pixels[idx:idx+4]) for idx in range(0,len(sur.pixels),4))) > 3
                    if h==48 and io is None:
                        assert (w,hh)==(220,37)
                    for y in range(h):
                        line[y]+=bytes(sur.pixels[((y+1)*sur.w-w)*4:(y+1)*sur.w*4])+bytes(32)
                    count+=1
                rows+=line
            save_png(destination/("Windows"+str(h)+".png"),rows)
        finally:
            sur.close()

    class Widget(Offscreen):
        def __init__(self,x,y,w,h,cls):
            assert cls==m.SURFACE_CLASS
            super().__init__(w,h)
            self.topmost=self.pump=self.show=Mock()
            self.fade=self.hovered=Mock(return_value=False)
            self.positions=[]
            self.saved=[]

        def view(self,*args):
            self.positions.append(args)

        def present(self):
            self.saved.append(m.load_settings())
            assert self.positions[-1][0]+self.positions[-1][3]==1492

    legacy = ("text","pixel",*PALETTES,"unknown",None,[],{"invalid":"theme"})
    with tempfile.TemporaryDirectory() as t, patch.object(m,"SETTINGS",Path(t)/"sysmon.json"), \
         patch.object(m.taskbar,"spot",lambda:(1500,1000,48)), \
         patch.object(m.taskbar,"fullscreen_app",lambda:False), \
         patch.object(m.startup,"is_on",lambda *a:False), \
         patch.object(m.overlay,"on_top",lambda *a:False), \
         patch.object(m,"write_ico",Mock()), patch.object(m,"Tray",Mock(return_value=Mock(hwnd=0))), \
         patch.object(m,"IoMeter",Mock(return_value=Mock(read=lambda:(13,512,1024)))), \
         patch.object(m,"Surface",Widget), patch.object(m,"cpu_times",lambda:(100,1000)), \
         patch.object(m,"memory",lambda:(22,14.4,63.9)):
        assert not m.SETTINGS.exists() and m.load_settings()==("both","slate",False)
        for key in legacy:
            m.SETTINGS.write_text(json.dumps({"theme":key,"mem":"gb","io":True}),encoding="utf-8")
            assert m.load_settings()==("gb","slate",True)
        m.SETTINGS.write_text('{"theme":"neon","mem":"pct","io":true}',encoding="utf-8")
        widget=m.Monitor()
        assert (widget.mode,widget.theme,widget.io_on)==("pct","slate",True)
        assert [name for name,_,checked in widget.menu()[1][1] if checked]==["Slate"]
        for cid in [*m.THEMES,60,61,62,m.IO,m.IO,m.EXIT]:
            widget.commands.put(cid)
        widget.run()
        assert [t[1] for t in widget.surface.saved[:6]]==list(ui.BACKGROUNDS)
        assert widget.surface.saved[-1]==("both","relay",True)
        assert [pos[3] for pos in widget.surface.positions]==[332,220,332]
        restarted=m.Monitor()
        try:
            assert (restarted.mode,restarted.theme,restarted.io_on)==("both","relay",True)
            assert [name for name,_,checked in restarted.menu()[1][1] if checked]==["Relay"]
        finally:
            restarted.surface.close()

    assert count==96
    report={"frozen":bool(getattr(m.sys,"frozen",False)),"gdi_frames":count,"menu_transitions":11,
            "legacy_cases":len(legacy),"fresh_profile":True,"restart_saved_selection":True,
            "themes":list(ui.BACKGROUNDS),"native_px":[220,37],"io_native_px":[332,37],
            "png_sha256":{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in destination.glob("*.png")}}
    (destination/"report.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
