"""Cached faucet artwork. Simulation geometry stays in weather.py."""
import math
from functools import lru_cache


def normalize(style):
    return "b" if style == "b" else "a"


def clamp(v, lo=0.0, hi=1.0):
    return min(hi, max(lo, v))


def bgra(color, a):
    a = round(clamp(a, 0, 255))
    r, g, b = color
    return (b * a // 255, g * a // 255, r * a // 255, a)


def over(dst, src):
    k = 255 - src[3]
    return tuple(s + d * k // 255 for s, d in zip(src, dst))


def mix(one, two, k):
    k = clamp(k)
    return tuple(round(a + (b - a) * k) for a, b in zip(one, two))


def ellipse(x, y, cx, cy, rx, ry):
    return (math.hypot((x-cx)/rx, (y-cy)/ry) - 1) * min(rx, ry)


def tube(x, y, ax, ay, bx, by, radius):
    vx, vy = bx-ax, by-ay
    t = clamp(((x-ax)*vx + (y-ay)*vy)/(vx*vx + vy*vy))
    return math.hypot(x-ax-vx*t, y-ay-vy*t) - radius


def facet(x, y, points):
    return min(((b[0]-a[0])*(y-a[1]) - (b[1]-a[1])*(x-a[0])) /
               math.hypot(b[0]-a[0], b[1]-a[1])
               for a,b in zip(points, points[1:]+points[:1]))


def spans(row):
    j = 0
    while j < len(row):
        while j < len(row) and row[j][3] == 0:
            j += 1
        start = j
        while j < len(row) and row[j][3] != 0:
            j += 1
        if start < j:
            yield start, bytes(c for p in row[start:j] for c in p)


@lru_cache(maxsize=2)
def fixture(style, w, h, nozzle):
    """A glazed body and brass fittings; B smoked-glass bevels and titanium."""
    a = normalize(style) == "a"
    art = []
    for iy in range(h):
        row = []
        for ix in range(w):
            # Normalize to the original 42x33 footprint and x=34 nozzle anchor.
            x = (ix + .5 - nozzle) * 34 / max(1, nozzle) + 34
            y = (iy + .5) * 33 / h
            p = (0, 0, 0, 0)

            def coat(distance, color, opacity=255):
                nonlocal p
                p = over(p, bgra(color, opacity * clamp(.5 - distance)))

            if a:
                plate = ellipse(x,y,8,18,7,12)
                brass = mix((107,65,32), (236,185,110), .25 + .62*math.exp(-((x-5)/4)**2) - .12*math.sin(y*.48))
                coat(plate, brass)
                coat(abs(ellipse(x,y,8,18,5.8,10.8))-.32,(255,212,143),155)
                cap = min(tube(x,y,14,9,14,17,3.7), ellipse(x,y,15,7,4.7,3.3))
                body = min(tube(x,y,11,19,20,18,5.8), tube(x,y,20,18,27,20,5.6),
                           tube(x,y,27,20,32,24,5.2), tube(x,y,32,24,34,28,4.6), cap)
                band=.45+.4*math.exp(-((y-(15+max(0,x-20)*.40))/3.3)**2)
                glaze = mix((124,101,78),(255,243,215),band + .1*math.sin((x-y)*.11))
                coat(body, glaze)
                coat(body+.75, (255,250,234), 58*math.exp(-((y-(15+max(0,x-20)*.35))/1.4)**2))
                coat(tube(x,y,18,6,27,6,1.8), mix((137,82,43),(247,203,122), clamp((7.8-y)/3.5)))
                coat(ellipse(x,y,27,6,1.9,1.9),(236,187,119))
                coat(ellipse(x,y,34,30.6,6,2.1), mix((113,74,40),(248,197,104),clamp((32-y)/3)))
                coat(ellipse(x,y,34,32,3.9,.65),(63,41,29))
            else:
                plate = [(1,12),(7,8),(13,9),(13,24),(7,27),(1,26)]
                shade = clamp(.86-(y-9)*.031 + .07*math.sin(y*2.7))
                coat(-facet(x,y,plate),mix((68,83,102),(238,244,245),shade))
                shell = [(11,12),(18,9),(41,12),(41,26),(37,32),(11,25)]
                coat(-facet(x,y,shell), (83,143,183), 105)
                top = [(11,12),(18,9),(41,12),(36,17)]
                coat(-facet(x,y,top), mix((77,113,147),(192,228,248),clamp((20-x)/18 + .22)),175)
                front = [(11,12),(36,17),(37,31),(11,25)]
                coat(-facet(x,y,front),mix((28,64,102),(107,173,214),clamp((x-10)/37)),100)
                end = [(36,17),(41,12),(41,26),(37,32)]
                coat(-facet(x,y,end),(166,215,240),165)
                coat(tube(x,y,11,12,36,17,.32),(229,250,255),225)
                coat(tube(x,y,11,24.8,37,31.2,.47),(189,236,255),220)
                coat(tube(x,y,38,16,40,25,.38),(215,245,255),160)
                coat(ellipse(x,y,9,11,4.1,1.8),(205,221,234),240)
                # Thin slit and a lip covering the first water row at x=nozzle.
                coat(tube(x,y,29.5,30.4,38.5,30.4,1),(22,46,67),240)
                coat(tube(x,y,29.5,31.9,38.5,31.9,.65),(199,235,252),240)
            row.append(p)
        art.extend((iy, x*4, data) for x,data in spans(row))
    return tuple(art)


def palette(style):
    if normalize(style) == "a":
        return (191,222,230), (64,128,153), (213,239,241), (130,72)
    return (153,208,234), (31,90,153), (166,223,255), (158,80)


def jet_rows(style, h, gravity, initial, width0, extra=0):
    prism = normalize(style) == "b"
    made, result = {}, []
    for y in range(h):
        scale = math.sqrt(initial / math.hypot(initial, math.sqrt(2*gravity*y)))
        # Water begins at the nozzle; A tapers earlier, B retains a sheet.
        width = max(7 if prism else 2, round(width0 * scale * (1.42 if prism else .68))) + extra
        if width not in made:
            phases = []
            for gain in (1.18, .88):
                row = []
                for x in range(width):
                    u = x / max(1,width-1)
                    peak = math.exp(-((u-(.28 if prism else .38))/.19)**2)
                    rim = math.exp(-((u-.85)/.13)**2)
                    if prism:
                        color = mix((89,163,216),(232,248,255),peak)
                        opacity = (25+122*peak+100*rim)*gain
                    else:
                        color = mix((157,180,180),(255,246,213),peak)
                        opacity = (34+144*peak+49*rim)*gain
                    row.extend(bgra(color, opacity))
                phases.append(bytes(row))
            made[width] = (width//2,*phases)
        result.append(made[width])
    return tuple(result)


@lru_cache(maxsize=2)
def ripples(style):
    """Finite, sparse ring frames. A has deeper arcs; B has longer grazing ellipses."""
    prism = normalize(style) == "b"
    radius, vertical = (46, 4.8) if prism else (22, 6.8)
    color = (179,229,253) if prism else (224,233,220)
    frames = []
    size = math.ceil(radius) + 2
    ysize = math.ceil(vertical)+1
    for frame in range(24):
        rows = []
        for y in range(-ysize,ysize+1):
            row = []
            for x in range(-size,size+1):
                q = math.hypot(x/radius, y/vertical)
                alpha = 0.0
                for i in range(3):
                    t = (frame/24 + i/3)%1
                    r = .13+.87*t
                    edge = clamp(1-abs(q-r)*(17 if prism else 14))
                    fade = (1-t)**1.3 * min(1,t*10)
                    alpha = max(alpha, (135 if y <= 0 else 60)*fade*edge)
                row.append(bgra(color, alpha))
            rows.extend((y,x-size,data) for x,data in spans(row))
        frames.append(tuple(rows))
    return tuple(frames)


def impact_rings(style, on, nx, hit, h, now):
    """Decorative impact rings with no simulation side effects."""
    frame = int(max(0,now-on)*27) % 24
    return ((min(h-1,int(hit))+dy,nx+dx,row) for dy,dx,row in ripples(style)[frame])
