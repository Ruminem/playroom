"""Small transparent scenes. Coordinates and clocks belong to one Weather board."""
import math
import random
from functools import lru_cache
from math import sin, cos, pi

import drift
import weather_art

KINDS = {81: ("stars", "별자리"), 82: ("ripples", "물의 파문"),
         83: ("flight", "종이비행기"), 84: ("blossom", "벚꽃"),
         85: ("moths", "빛나방"), 86: ("crystal", "투명 크리스털"), 87: ("stardust", "별빛 모래")}
INTERACTIVE = frozenset(drift.COUNTS)
WHITE = (249, 252, 255)
BLUE = (161, 216, 255)
GOLD = (255, 223, 160)
CHAINS = (((42,122),(154,65),(214,122),(329,96),(409,152),(493,110)),
          ((710,198),(739,125),(817,99),(876,151),(828,226),(710,198),(665,288)),
          ((1017,486),(1085,425),(1156,484),(1204,452),(1239,570)),
          ((107,605),(205,565),(272,622),(360,605),(418,646)))
CENTERS = ((724,343),(383,514),(1060,552),(578,162),(888,429),(154,610),(1116,294),
           (569,611),(856,195),(450,405),(984,599),(232,145),(701,491),(1170,375),
           (520,201),(766,571),(927,315))


@lru_cache(maxsize=2048)
def ink(rgb, alpha):
    r, g, b = rgb
    return bytes((b*alpha//255, g*alpha//255, r*alpha//255, alpha))


@lru_cache(maxsize=1)
def alpha_lut():
    return tuple(bytes(value*k//255 for value in range(256)) for k in range(256))


def line(x, y, u, v):
    steps = max(1, round(max(abs(x-u), abs(y-v))))
    return tuple((round(x+(u-x)*j/steps), round(y+(v-y)*j/steps)) for j in range(steps+1))


@lru_cache(maxsize=96)
def spark(size, level, color):
    result = []
    radius = 4*size
    for y in range(-radius, radius+1):
        for x in range(-radius, radius+1):
            r = math.hypot(x, y)/size
            k = max(0, 1-r*.94) + .22*math.exp(-r*r*.35)
            if not x or not y:
                k += .46*max(0, 1-r/4)**2
            a = min(255, int(level*17*k))
            if a > 3:
                result.append((x,y,ink(color,a)))
    return result


@lru_cache(maxsize=96)
def glow_rows(size, level, color):
    rows = {}
    for x,y,data in spark(size,level,color):
        rows.setdefault(y, []).append((x,data))
    return [(row[0][0], y, b"".join(data for _,data in row)) for y,row in rows.items()]


def location(i, t):
    if i == 0:
        return -90+t*258, 208-96*sin(1.21*t)+23*sin(2.42*t)
    if i == 1:
        return 1380-t*214, 530+67*sin(1.63*t+.6)
    return 700+t*157, 368+53*cos(1.82*t)


@lru_cache(maxsize=3024)
def petal(layer, hue, angle, flip):
    return weather_art.spans(f"p{layer}.{hue}.{angle}.{flip}")


class Scene:
    def __init__(self, kind, width, height):
        self.motion = drift.Drift(kind, width, height) if kind in INTERACTIVE else None
        self.draw = None if self.motion else getattr(self, kind)
        self.w, self.h = width, height
        self.sx, self.sy = width/1280, height/720
        self.scale = max(.65, min(2, self.sx, self.sy))
        self.t = 0
        rng = random.Random(177)
        if kind == "stars":
            self.dust = [(rng.randrange(width),rng.randrange(height),rng.random()*6)
                         for _ in range(410)]
            self.chains = []
            for chain in CHAINS:
                points = [(round(x*self.sx),round(y*self.sy)) for x,y in chain]
                self.chains.append((list(dict.fromkeys(points)),
                                    [line(*p,*q) for p,q in zip(points,points[1:])]))
        elif kind == "blossom":
            self.flowers = [(rng.random()*width,rng.random()*height,rng.random()*6.28,
                             rng.choice((0,0,1,1,2)),rng.randrange(4),rng.uniform(.65,1.35))
                            for _ in range(256)]

    def frame(self, pixels, stride, dt, amount, cursor=None):
        self.t += dt
        if self.motion:
            self.px, self.stride = pixels, stride
            try:
                self.motion.frame(self, dt, amount, cursor)
            finally:
                self.px = None
            return
        if not amount:
            return
        self.px, self.stride = pixels, stride
        try:
            self.draw(self.t, amount, cursor)
        finally:
            self.px = None

    def point(self, x, y, data):
        if 0 <= x < self.w and 0 <= y < self.h:
            pos = y*self.stride+x*4
            if self.px[pos+3] < data[3]:
                self.px[pos:pos+4] = data

    def spans(self, x, y, rows):
        for dx,dy,data in rows:
            yy, left = y+dy, (x+dx)*4
            if 0 <= yy < self.h:
                lo, hi = max(0,left), min(self.w*4,left+len(data))
                if lo < hi:
                    off = yy*self.stride
                    self.px[off+lo:off+hi] = data[lo-left:hi-left]

    def blend_spans(self, x, y, rows):
        """Draw premultiplied BGRA sprites over each other without erasing their halos."""
        lut = alpha_lut()
        for dx, dy, data in rows:
            yy, left = y+dy, (x+dx)*4
            if not 0 <= yy < self.h:
                continue
            lo, hi = max(0, left), min(self.w*4, left+len(data))
            if lo >= hi:
                continue
            off = yy*self.stride
            src = data[lo-left:hi-left]
            dst = self.px[off+lo:off+hi]
            # Most sprites do not overlap: copy onto a clear row at full speed.
            if not int.from_bytes(dst, "little"):
                self.px[off+lo:off+hi] = src
                continue
            out = bytearray(dst)
            for i in range(0, len(src), 4):
                a = src[i+3]
                if not a:
                    continue
                if a == 255 or not out[i+3]:
                    out[i:i+4] = src[i:i+4]
                    continue
                scale = lut[255-a]
                out[i] = src[i] + scale[out[i]]
                out[i+1] = src[i+1] + scale[out[i+1]]
                out[i+2] = src[i+2] + scale[out[i+2]]
                out[i+3] = a + scale[out[i+3]]
            self.px[off+lo:off+hi] = out

    def stars(self, t, amount, cursor):
        for x,y,p in self.dust[:round(4.1*amount)]:
            self.point(x,y,ink(WHITE,int(84+61*sin(t*1.4+p))))
        for i,(points,paths) in enumerate(self.chains):
            for j,path in enumerate(paths):
                k = min(1,max(0,.8+.72*sin(t*1.3-i*1.7-j*.54)))
                color = ink(BLUE,round(k*min(155,amount*2)))
                for x,y in path[:round(len(path)*k)]:
                    self.point(x,y,color)
            for j,(x,y) in enumerate(points):
                a = sin(t*1.8+i+j*2)
                size = 2 if j%3 else 3
                level = round(min(1,amount/40)*(12+2*a))
                gold = int((i+j)%4 == 0)
                self.spans(x, y, weather_art.spans(f"s{size}.{level}.{gold}"))

    def ripples(self, t, amount, cursor):
        import ripple
        ripple.draw(self, t, amount, CENTERS)

    def flight(self, t, amount, cursor):
        for i,s in enumerate((1,.71,.43)):
            if amount < (1,25,45)[i]:
                break
            offset = 5 if i == 2 else 0
            age = (t+offset)%max((7,8,11)[i],min(18,350/amount))-offset
            for j in range(22):
                u = age-j*.063-.09
                x,y = location(i,u)
                a,b = location(i,u-.032)
                color = ink(BLUE,int(160*(1-j/22)**1.6*s))
                for dx,dy in line(x*self.sx,y*self.sy,a*self.sx,b*self.sy):
                    self.point(dx,dy,color)
            x,y = location(i,age)
            xx,yy = location(i,age+.01)
            a = math.atan2((yy-y)*self.sy,abs(xx-x)*self.sx)
            roll = .64+.33*cos(age*2.6+i)
            pose = weather_art.plane(i, round(41*roll*s), round(math.degrees(a)), self.scale)
            self.spans(round(x*self.sx), round(y*self.sy), pose)

    def blossom(self, t, amount, cursor):
        for x,y,p,k,h,v in self.flowers[:round(2.56*amount)]:
            flow = 10*sin(.011*x+.016*y-1.36*t)+5*sin(.019*x-.009*y+.91*t)
            xx = (x-25*t+flow*1.2+34*sin(p+t*v*1.5)+40)%(self.w+80)-40
            yy = (y+t*(29+15*k)*v+60)%(self.h+100)-60+15*cos(t*1.7+p)
            if cursor:
                dx,dy = xx-cursor[0],yy-cursor[1]
                distance = dx*dx+dy*dy
                if distance < 108000:
                    force = 1.7*math.exp(-distance/10400)
                    xx,yy = xx+dx*force,yy+dy*force
            rows = petal(k,h,int((p+t*v*.64)*18/pi)%36,round(6*abs(cos(t*v*2+p))))
            self.spans(round(xx),round(yy),rows)
