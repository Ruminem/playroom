"""Original low-profile aquatic dioramas for Weather. Premultiplied BGRA; stdlib only."""
import hashlib
import json
import re
from pathlib import Path
from functools import lru_cache
from math import atan2, cos, exp, hypot, pi, sin, sqrt, tau
from random import Random

STYLES = ("a", "b")
_PALETTES = {
    "a": ((178, 136, 89), (246, 205, 138), (51, 141, 138)),
    "b": ((95, 104, 176), (169, 194, 249), (47, 98, 180)),
}


def _clamp(x):
    return min(1., max(0., x))


def _bgra(color, a):
    a = max(0, min(255, round(a)))
    return bytes((*(max(0, min(a, round(v * a / 255))) for v in reversed(color)), a))


def _mix(c, d, t):
    return tuple(v + (w - v) * t for v, w in zip(c, d))


def _ell(x, y, cx, cy, rx, ry, tilt=0):
    x, y = x - cx, y - cy
    u, v = x * cos(tilt) + y * sin(tilt), y * cos(tilt) - x * sin(tilt)
    return hypot(u / rx, v / ry)


def _line(x, y, x1, y1, x2, y2):
    a, b = x2 - x1, y2 - y1
    t = _clamp(((x - x1) * a + (y - y1) * b) / (a * a + b * b or 1))
    return hypot(x - x1 - t * a, y - y1 - t * b)


class _Art:
    """Small offline-style sprites composed once into BGRA runs, never redrawn per frame."""
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.px = [bytearray(w * 4) for _ in range(h)]

    def layer(self, rect, shade):
        x0, y0, x1, y1 = rect
        for y in range(max(0, y0), min(self.h, y1)):
            row = self.px[y]
            for x in range(max(0, x0), min(self.w, x1)):
                hit = shade(x + .5, y + .5)
                if hit is None:
                    continue
                c, a = hit
                if a <= .5:
                    continue
                s = _bgra(c, a)
                j = 4 * x
                row[j:j+4] = bytes(s[k] + row[j+k] * (255 - s[3]) // 255 for k in range(4))

    def ellipse(self, cx, cy, rx, ry, c, a=255, tilt=0, highlight=None):
        m = int(max(rx, ry) + 2)
        def shade(x, y):
            d = _ell(x, y, cx, cy, rx, ry, tilt)
            if d > 1 + 1 / min(rx, ry):
                return None
            gloss = _clamp(.54 + .62 * (cy - y) / max(ry, rx * .4) - .36 * d * d)
            col = _mix(c, highlight or c, gloss)
            return col, a * _clamp(.5 + (1 - d) * min(rx, ry))
        self.layer((int(cx)-m, int(cy)-m, int(cx)+m+1, int(cy)+m+1), shade)

    def stroke(self, points, rad, c, a=255):
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            pad = rad + 1.5
            self.layer((int(min(ax,bx)-pad), int(min(ay,by)-pad),
                        int(max(ax,bx)+pad)+1, int(max(ay,by)+pad)+1),
                       lambda x, y: (c, a * _clamp(rad + .5 - _line(x,y,ax,ay,bx,by))))

    def runs(self, flip=False):
        out = []
        for y, b in enumerate(self.px):
            pixels = [bytes(b[i:i+4]) for i in range(0, len(b), 4)]
            if flip:
                pixels.reverse()
            i = 0
            while i < len(pixels):
                j = i
                while j < len(pixels) and not pixels[j][3]:
                    j += 1
                i = j
                while j < len(pixels) and pixels[j][3]:
                    j += 1
                if j != i:
                    out.append((y, i, b"".join(pixels[i:j])))
                i = j
        return self.w, self.h, tuple(out)


@lru_cache(maxsize=8)
def _bank(style, variant):
    art = _Art(184, 99)
    rng = Random(310 + variant)
    for i in range(18):
        x = rng.uniform(19, 165)
        v = sin(pi * x / 184)
        ry = rng.uniform(3, 17) * (.55 + .45*v)
        y = rng.uniform(94 - v * 14, 96)
        rx = rng.uniform(10, 35)
        if style == "a":
            c = rng.choice(((106, 88, 65), (126, 108, 79), (145, 92, 53), (149, 123, 83)))
            hi = rng.choice(((237, 205, 148), (204, 191, 143), (233, 179, 102)))
        else:
            c = rng.choice(((32, 54, 122), (55, 58, 133), (74, 74, 152)))
            hi = rng.choice(((131, 169, 244), (169, 171, 246), (89, 183, 215)))
        art.ellipse(x, y, rx, ry, c, 253, rng.uniform(-.17, .17), hi)
        for _ in range(9):
            xx, yy = x + rng.uniform(-.67,.67)*rx, y - rng.uniform(.05,.55)*ry
            art.ellipse(xx, yy, rng.uniform(.4,1.3), .55, hi, rng.randint(35,120))
    for i in range(15 if style == "a" else 10):
        x = rng.uniform(30, 154)
        height = rng.uniform(13, 66) * (.66 + .34 * sin(pi*x/184))
        bend = rng.uniform(-25, 24)
        points = [(x + bend * (j/8)**1.7, 89 - height*j/8) for j in range(9)]
        if style == "a":
            art.stroke(points, .56, (163, 146, 76), 212)
            light = rng.choice(((170, 181, 94), (195, 155, 83), (194, 129, 76), (138, 175, 80)))
            for j in range(3,9):
                px, py = points[j]
                side = 1 if j % 2 else -1
                art.ellipse(px + side*3, py-2, rng.uniform(3, 6), rng.uniform(1,2.5),
                            light, 220, -.58*side, (234, 205, 130))
        else:
            art.stroke(points, 1.75, (49, 72, 171), 224)
            art.stroke([(px-.8,py) for px,py in points], .45, (101, 146, 226), 204)
            for j in (3,5,7):
                px, py = points[j]
                side = 1 if j % 2 else -1
                fork = [(px,py),(px+side*6.5,py-3),(px+side*9,py-10)]
                art.stroke(fork, 1.15, (88, 97, 205), 248)
                art.ellipse(fork[-1][0],fork[-1][1],.85,.9,(153,175,250),211)
    if style == "b":
        for cx, cy, tilt in ((37, 92, -.25), (145, 88, .18)):
            def shade(x,y):
                X,Y=x-cx,y-cy
                u,v=X*cos(tilt)+Y*sin(tilt),Y*cos(tilt)-X*sin(tilt)
                q=hypot(u/15,v/15); aa=atan2(u,-v)
                reach=.96+.039*cos(aa*22)
                mask=_clamp((reach-q)*14)*_clamp((1.25-abs(aa))*8)
                ridged=(.5+.5*cos(aa*22))*.38 + (1-q)*.20 + .27
                return _mix((79,108,189),(225,207,249),_clamp(ridged)),250*mask
            art.layer((int(cx)-17,int(cy)-17,int(cx)+17,int(cy)+6),shade)
    return art.runs(bool(variant))


# Palette/silhouette families ordered to maximize contrast even at the default sparse count.
# The renderer still moves each rigid sprite along the same path; these are static new bodies.
FISH_SPECIES = ("honey", "clown", "neon", "butterfly", "guppy")


@lru_cache(maxsize=10)
def _tropical(species, flip):
    if species == "honey":
        return _creature("a", int(flip))
    art = _Art(59, 27)
    if species == "clown":
        art.ellipse(16,14,7,4,(215,91,64),240,.3)
        art.ellipse(32,13,13,7.5,(244,117,70),255, -.1,(255,186,111))
        for dx in (24,35):
            art.stroke([(dx+2,8),(dx,12),(dx+1,17)],1.5,(255,235,193),255)
        ex,ey=40.8,11.9
    elif species == "neon":
        art.ellipse(17,13,7,3,(102,145,189),225,.22)
        art.ellipse(32,13,16,4.9,(65,120,165),248,-.04,(106,178,205))
        art.stroke([(18,13),(30,11),(43,11)],.9,(125,234,248),255)
        art.stroke([(24,15),(32,16),(44,14)],.75,(255,133,129),250)
        ex,ey=43,12.5
    elif species == "butterfly":
        art.ellipse(19,14,6,4,(242,163,73),235,-.25)
        art.ellipse(32,13,10,10,(246,193,81),255,-.37,(255,229,146))
        art.stroke([(30,5),(28,10),(28,18)],1.45,(255,243,192),249)
        art.stroke([(38,7),(39,13),(37,19)],1.05,(111,78,91),250)
        ex,ey=40.2,11.3
    elif species == "guppy":
        # Tiny grape fan and silver-mint body: silhouette distinct even without color.
        art.ellipse(15,13,10,8,(183,111,164),240,.15,(237,168,195))
        art.ellipse(30,13,12,4.4,(92,174,156),255,-.08,(191,233,197))
        for xy in ((11,10),(13,14),(17,17)):
            art.ellipse(*xy,.65,.6,(248,199,179),220)
        ex,ey=38,11.95
    else:
        raise ValueError("unknown tropical fish artwork")
    art.ellipse(ex,ey,1.45,1.5,(33,38,53),255)
    art.ellipse(ex-.40,ey-.44,.47,.52,(254,237,203),255)
    return art.runs(flip)


@lru_cache(maxsize=16)
def _creature(style, variant, arms=True):
    if style == "a":
        art = _Art(59, 27)
        def body(x,y):
            d = _ell(x,y,31,13,20,7.1,-.07)
            spec = _clamp(.59 + .56*(12-y)/6 - .32*d)
            return _mix((92,121,132),(244,221,172),spec),235*_clamp(4*(1.04-d))
        def tail(x,y):
            q=(19-x)/17
            v=abs(y-13.5)
            t=_clamp(1-abs(q-.43)*.32)
            return (181,208,217),120*t*_clamp(7.5*q-v+.8)*_clamp(1.15-q)*_clamp((q+.05)*10)
        art.layer((0,3,22,24),tail)
        art.layer((10,4,53,22),body)
        art.stroke([(13,14),(23,11),(38,10),(47,10)],.65,(243,174,94),238)
        art.stroke([(21,15),(29,16),(41,14)],.42,(118,190,211),211)
        art.ellipse(44,12,2.1,2,(39,45,60),250)
        art.ellipse(43.5,11.5,.63,.64,(249,236,197),238)
        for x in (24,28,32,36,40):
            art.ellipse(x,14,.56,.6,(240,219,172),118)
    else:
        size=1 if variant%2 else .76
        art = _Art(68, 84)
        ax, cy = 34, 34
        for k in range(12 if arms else 0):
            fin = (k-5.5)*4.1*size
            pts=[(ax+fin + 2.2*sin(j*.46+k*.7)+.14*j*(k-5), cy + j*(1.9 + .045*k)*size) for j in range(19)]
            art.stroke(pts, .36 if k%3 else .55, (119+k*4,133,241),83 if k%3 else 135)
        def bell(x,y):
            d = _ell(x,y,ax,cy,27*size,23*size)
            if y > cy+1 or d > 1.08:
                return None
            rim=exp(-((d-.945)*13)**2); w=.45+.55*abs(cos(atan2(x-ax, cy-y)*13))**7
            return _mix((105,113,225),(218,179,249),.16+.72*rim), (58+111*rim+19*w)*_clamp((1.04-d)*18)
        art.layer((4,6,64,36),bell)
        art.ellipse(ax,cy,26*size,6*size,(118,118,219),140,0,(191,158,244))
        for k in range(4):
            px=ax+(-6 if k%2 else 6)*size
            py=cy-(12 if k<2 else 18)*size
            def halo(x,y,px=px,py=py):
                d=_ell(x,y,px,py,4.5*size,2.7*size, .27 if px>ax else -.27)
                return (226,176,247),215*exp(-((d-.85)*4.4)**2)
            art.layer((int(px)-7,int(py)-6,int(px)+7,int(py)+6),halo)
    return art.runs(style=="a" and variant%2)


_JELLY_ASSETS = Path(__file__).resolve().parent / "aquarium_assets"
_JELLY_W, _JELLY_H, _BELL_Y = 68, 84, 34


@lru_cache(maxsize=2)
def _jelly_loop(variant):
    """Optional tail-only raw RGBA from a visual-QA-approved real Gemini video."""
    try:
        doc = json.loads((_JELLY_ASSETS / "jelly.json").read_text(encoding="utf-8"))
        if doc["version"] != 1:
            return None
        clip = doc["clips"]["small" if variant == 0 else "large"]
        src = clip["source"]
        if (clip["status"] != "verified" or src["generator"] != "Gemini Veo"
                or src["mode"] != "extracted_native_frames" or not re.fullmatch(r"[0-9a-f]{64}", src["sha256"])):
            return None
        count, fps = clip["frame_count"], clip["fps"]
        if (type(count) is not int or not 12 <= count <= 120 or type(fps) not in (int, float)
                or not 12 <= fps <= 30 or clip["size"] != [_JELLY_W, _JELLY_H]
                or src["end_frame"] - src["start_frame"] != count):
            return None
        unit = _JELLY_W * _JELLY_H * 4
        raw_file = _JELLY_ASSETS / ("jelly-small.rgba" if variant == 0 else "jelly-large.rgba")
        if raw_file.stat().st_size != count * unit:
            return None
        raw = raw_file.read_bytes()
        if len(raw) != count * unit or hashlib.sha256(raw).hexdigest() != clip["rgba_sha256"]:
            return None
        frames = [raw[i:i+unit] for i in range(0,len(raw),unit)]
        cut = _BELL_Y * _JELLY_W * 4
        alphas = [frame[cut+3::4] for frame in frames]
        if any(not any(a) for a in alphas) or len(set(alphas)) < max(4, count // 4):
            return None
        if any(any(frame[3:cut:4]) for frame in frames):
            return None  # generated pixels must never replace the original bell
        return fps, tuple(frames)
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return None


@lru_cache(maxsize=240)
def _jelly_frame(variant, index):
    _, frames = _jelly_loop(variant)
    rgba = frames[index]
    art = _Art(_JELLY_W, _JELLY_H)
    for y in range(_BELL_Y, _JELLY_H):
        row = art.px[y]
        for x in range(_JELLY_W):
            pos = 4 * (y * _JELLY_W + x)
            r, g, b, a = rgba[pos:pos+4]
            if a:
                row[x*4:x*4+4] = _bgra((r,g,b), a)
    return art.runs()


@lru_cache(maxsize=4)
def _orb(style):
    art = _Art(7,7)
    art.layer((0,0,7,7),lambda x,y: ((_PALETTES[style][1]), 132*exp(-((_ell(x,y,3.5,3.5,2.4,2.4)-.79)*6.2)**2)))
    return art.runs()


def _paint(px, stride, width, height, art, left, top):
    for y, x, data in art[2]:
        yi, xi, end = y + top, x + left, x + left + len(data)//4
        if not 0 <= yi < height or end <= 0 or xi >= width:
            continue
        lo, hi = max(0, xi), min(width, end)
        at = yi * stride
        px[at+4*lo:at+4*hi] = data[4*(lo-xi):4*(hi-xi)]


@lru_cache(maxsize=10)
def _fish_alpha_bounds(species, flip):
    art = _tropical(species, flip)
    runs = art[2]
    return (min(x for _,x,_ in runs), min(y for y,_,_ in runs),
            max(x+len(row)//4 for _,x,row in runs), max(y for y,_,_ in runs)+1)


@lru_cache(maxsize=170)
def _fish_opacity(species, flip, step):
    art = _tropical(species, flip)
    if step == 16:
        return art
    return art[0], art[1], tuple((y,x,bytes((c*step+8)//16 for c in row)) for y,x,row in art[2])


def _fish_slot(x, species, flip, lane, time, waterline, bed, protected, h):
    """Find an in-water interval for *every* nonzero sprite pixel; shell cutouts only fade."""
    w = len(waterline)
    left, top, right, bottom = _fish_alpha_bounds(species, flip)
    lo, hi = max(0, x+left), min(w, x+right)
    if lo >= hi:
        return None
    first = max(waterline[lo:hi]) + 2 - top
    last = min(bed[lo:hi]) - 2 - bottom
    if last < first:
        return None
    fraction = .27 + .16*(lane%4) + .08*sin(time*.67+lane*1.9)
    y = round(first + fraction*(last-first))
    lower = y+bottom
    # An opaque pill doesn't push animals up. Fade both on approach and on exit, even
    # when the mask and background sit at different physical heights.
    lead = 24
    near = lead
    for q in range(max(0,lo-lead),min(w,hi+lead)):
        if lower > h-protected[q]:
            if lo <= q < hi:
                return None
            distance = lo-q if q < lo else q-hi+1
            near = min(near,distance)
    k = near/lead
    step = round(16*k*k*(3-2*k))
    return (y,step) if step else None


def _runs(profile):
    out = []
    x = 0
    for i, n in enumerate(profile):
        if i and profile[x] != n:
            out.append((x,i,profile[x]))
            x = i
    if profile:
        out.append((x,len(profile),profile[x]))
    return out


def reset(board):
    """Keep model defaults. Initialize our style's state without touching pets or other modes."""
    board.aq_scene = {"key":None, "masked":None, "start":None}
    if hasattr(board, "breaths"):
        board.breaths.clear()


def _background(board, style, strength, rays):
    w,h,stride=board.w,board.h,board.stride
    base=getattr(board,"goal",None) or board.base
    # Where native layout exposes an opening, the sand has a single physical y (the panel
    # bottom), even behind an opaque pill. Never decorate the top of a known floating pill.
    offset=0
    landing=[]
    for width in ([p.w for p in getattr(board,"pieces",())] or [w]):
        fragment=base[offset:offset+width]
        landing.extend(fragment if all(fragment) else [0]*len(fragment))
        offset+=width
    if len(landing)!=w:
        landing=[0]*w if 0 in base else base
    rows=min(h,max(100,min(195,round(h*.23)))+max(landing,default=0))
    start=h-rows
    color,bright,tint=_PALETTES[style]
    rng=Random(828 if style=="a" else 912)
    t=[(rng.uniform(-.36,.36), rng.random()) for _ in range(w)]
    tile=bytearray(rows*stride)
    floor=tuple(int(max(5,min(16, 8+2.3*sin(x*.016)+1.7*sin(x*.054+t[x][1])
                              +8*max(0,1-min(x,w-x)/92)))) for x in range(w))
    if len(board.pile.h)==w:
        board.pile.h=[f if not b or b==land else 0 for f,b,land in zip(floor,base,landing)]
    power=.59+.41*_clamp(strength/70)
    gloss=.32+.68*_clamp(rays/95)
    reach=max(28,min(100,h*.13))
    def table(start,end):
        return [b"".join(_bgra(_mix(start,end,i/30),a) for a in range(256)) for i in range(31)]
    sandtab, watertab=table(color,bright),table(tint,bright)
    def lookup(tab,mix,alpha):
        a=4*max(0,min(255,round(alpha)))
        return tab[round(mix*30)][a:a+4]
    for x in range(w):
        wall=landing[x]
        edge=(sin(x*.014)*.28 + cos(x*.045)*.17 + .55)
        xlight=t[x]
        for off in range(min(rows,wall+round(reach))):
            y=h-off-1
            f=off-wall
            if f < 0 or off < base[x]:
                continue
            ph=floor[x]
            if f < ph:
                p=(f+.45)/ph
                n=xlight[0]*.5 + .15*sin(x*.67+off*4.87) + .05*sin(x*1.94-off*6.9)
                sh=_clamp(.14+.40*p+.22*edge+n)
                value=lookup(sandtab,sh,(174+60*p)*power)
            else:
                d=(f-ph)/reach
                if d>=1:
                    continue
                a=(1-d)**3*54*power
                wave=sin(x*.064+f*.48+1.5*cos(x*.021-f*.29))+sin(x*.041-f*.75)
                light=(max(0,wave/2)**8)*(1-d)*gloss
                value=lookup(watertab,light*.9,a+65*light*power)
            i=(y-start)*stride+4*x
            tile[i:i+4]=value
    decorations=[]
    for lo,hi,step in _runs(base):
        run=hi-lo
        if step==0 and run>=86:
            if lo==0 or hi==w:
                decorations.append((min(w-184,max(-41,round(lo+18 if lo==0 else hi-152))), (lo==0)))
            elif run>=290:
                decorations.append((round((lo+hi)/2)-92, False))
    if not decorations and w>=280:
        # Opaque/unrecognized bars: put a few plants above the protected rail, never draw through it.
        decorations=[(0, True),(w-184,False)]
    for x,left in decorations:
        ground=max(landing[max(0,x):min(w,x+184)],default=0)
        _paint(tile,stride,w,rows,_bank(style,int(left)),x,rows-ground-99)
    # Nominal submerged area uses the same physical floor and reach as the water raster.
    # The top of its nearly-transparent feather is deliberately excluded.
    waterline=tuple(h-wall-ph-round(reach*.49) for wall,ph in zip(landing,floor))
    bed=tuple(h-wall-ph for wall,ph in zip(landing,floor))
    return start, bytes(tile), waterline, bed


def draw(board, now):
    """Draw after clearing the frame; finish with mask() after pets have been drawn."""
    style=board.aquarium_style
    state=getattr(board,"aq_scene",None)
    if state is None:
        reset(board)
        state=board.aq_scene
    board.surface.clear()
    px,w,h,stride=board.surface.pixels,board.w,board.h,board.stride
    tank=board.tank
    strength=board.amount
    key=(style,strength,tank.get("rays",50))
    # Keep the old tiled bed during settling updates, but mask changes immediately. No raster rebuild per frame.
    floor_now=getattr(board,"goal",None) or board.base
    was=state.get("base")
    if state["key"] != key or was != floor_now:
        state["key"]=key
        state["base"]=floor_now
        state["tile"]=_background(board,style,strength,key[-1])
    start, tile, waterline, bed=state["tile"]
    px[start*stride:start*stride+len(tile)]=tile
    if state["start"] is None:
        state["start"]=now
    t=now-state["start"]
    f=min(12,max(0,round(tank.get("fish",7) * (1 if style=="a" else .62) * min(1,w/715))))
    if style=="a":
        for i in range(f):
            s=19+i%4*5
            offset=(t*s+i*(w+124)/max(1,f))%((w+124)*2)
            right=offset<w+124
            x=round((offset if right else (w+124)*2-offset)-62)
            species = FISH_SPECIES[i % len(FISH_SPECIES)]
            flip = not right
            slot = _fish_slot(x,species,flip,i,t,waterline,bed,floor_now,h)
            if slot is not None:
                y,opacity = slot
                _paint(px,stride,w,h,_fish_opacity(species,flip,opacity),x,y)
    else:
        for i in range(f):
            anchor=w*(.12+.76*(i+.37)/max(f,1))
            x=round(anchor+min(64,w*.08)*sin(t*.14+i*2.1))-34
            ground=board.base[min(w-1,max(0,x+34))]
            depth=73+(i%3)*13+13*sin(t*.53+i)
            variant = i % 2
            top = h-ground-round(depth)
            loop = _jelly_loop(variant)
            if loop is None:
                _paint(px,stride,w,h,_creature(style,variant),x,top)
            else:
                fps, frames = loop
                index = int((t + i*.37) * fps) % len(frames)
                _paint(px,stride,w,h,_jelly_frame(variant,index),x,top)
                _paint(px,stride,w,h,_creature(style,variant,False),x,top)
    rate=min(16,max(0,int(tank.get("bubbles",50)/4.5)))
    for i in range(rate):
        x=round(w*((i*.618034+.094)%1)+4*sin(t*.53+i))
        ground=board.base[min(w-1,max(0,x))]
        y=h-ground-7-round((t*(7+i%4)+13*i) % max(12,min(90,h*.15)))
        _paint(px,stride,w,h,_orb(style),x,y)
    dt=min(.1,max(0.,now-state.get("last",now)))
    state["last"]=now
    if getattr(board,"breaths",None):
        live=[]
        for f in board.breaths[-70:]:
            f[1]-=f[2]*dt
            if f[1]>=h-max(120,h*.25):
                live.append(f)
                _paint(px,stride,w,h,_orb(style),round(f[0]+sin(f[5]+now*f[6]*2)),round(f[1]))
        board.breaths=live


def mask(board):
    """Never cover protected shells/HUD controls, even with a sprite or pet drawn above sand."""
    state=board.aq_scene
    # goal comes directly from native taskbar geometry; base may still be animating when a rail appears.
    profile=getattr(board,"goal",None)
    if profile is None:
        profile=board.base
    if state["masked"] is not profile:
        state["masked"]=profile
        state["cutouts"]=[(lo*4,hi*4,min(board.h,n),bytes((hi-lo)*4)) for lo,hi,n in _runs(profile) if n>0]
    px,h,stride=board.surface.pixels,board.h,board.stride
    for lo,hi,depth,zero in state["cutouts"]:
        for y in range(h-depth,h):
            o=y*stride
            px[o+lo:o+hi]=zero
