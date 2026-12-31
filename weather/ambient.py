"""Small transparent scenes. Coordinates and clocks belong to one Weather board."""
import math
import random
from functools import lru_cache
from math import sin, cos, pi

import drift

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


@lru_cache(maxsize=384)
def ring(radius):
    # Cache the ellipse perimeter, not a full image for each radius.
    steps = max(16, round(radius*1.68))
    points = set()
    for j in range(steps+1):
        a = j*pi/(2*steps)
        x, y = round(radius*cos(a)), round(radius*.32*sin(a))
        for dx, dy in ((x,y),(-x,-y),(-x,y),(x,-y)):
            points.add((dx,dy))
    return tuple((x,y, x*y > 0 and abs(x) < radius*.88) for x,y in points)


@lru_cache(maxsize=768)
def ring_offsets(radius, stride):
    return tuple((y*stride+x*4, bright) for x,y,bright in ring(radius))


def location(i, t):
    if i == 0:
        return -90+t*258, 208-96*sin(1.21*t)+23*sin(2.42*t)
    if i == 1:
        return 1380-t*214, 530+67*sin(1.63*t+.6)
    return 700+t*157, 368+53*cos(1.82*t)


def polygon(points, color):
    # Horizontal spans keep the cost proportional to sprite height.
    edges = list(zip(points, points[1:]+points[:1]))
    rows = []
    for y in range(math.floor(min(p[1] for p in points)), math.ceil(max(p[1] for p in points))):
        cuts = sorted(x+(u-x)*(y-b)/(v-b) for (x,b),(u,v) in edges if min(b,v) <= y < max(b,v))
        for a,b in zip(cuts[::2], cuts[1::2]):
            left = round(a)
            rows.append((left, y, color*max(1, round(b)-left)))
    return rows


@lru_cache(maxsize=1800)
def petal(layer, hue, angle, flip):
    r = (7,13,19)[layer]/100
    a = angle*pi/18
    def pt(x,y):
        x, y = x*r*(.27+.12*flip), y*r
        return x*cos(a)-y*sin(a), x*sin(a)+y*cos(a)
    outline = [(0,48),(-22,30),(-36,4),(-37,-20),(-27,-38),(-12,-43),
               (0,-28),(10,-43),(28,-39),(38,-17),(34,8),(20,31)]
    color = ((255,210,222),(255,179,202),(255,241,242),(245,155,181))[hue]
    rows = polygon([pt(*p) for p in outline], ink(color,(128,201,236)[layer]))
    if layer:
        rows += polygon([pt(0,46),pt(-9,6),pt(2,-22),pt(4,16),pt(18,6)], ink((235,138,171),190))
    return rows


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
                self.spans(x,y,glow_rows(2 if j%3 else 3,round(min(1,amount/40)*(12+2*a)),
                                         GOLD if (i+j)%4==0 else BLUE))

    def ripples(self, t, amount, cursor):
        gap = 24.5/amount
        for i,(x,y) in enumerate(CENTERS):
            age = (t+2.1-i*gap+.26)%(gap*len(CENTERS))-.26
            if age >= 2.6:
                continue
            x,y = round(x*self.sx),round(y*self.sy)
            if age < 0:
                y -= round(145*(age/.26)**2*self.scale)
                for dx,dy,data in spark(2,14,WHITE):
                    self.point(x+dx,y+dy,data)
                continue
            for j in range(4):
                u = (age-j*.135)/2.16
                if not 0 < u < 1:
                    continue
                radius = round(self.scale*(.74+.14*(i%4))*(4+143*(1-(1-u)**1.68)))
                a = min(1,11*u)*(1-u)**1.55*(1-.17*j)
                colors = ink(BLUE,round(157*a)),ink(WHITE,round(244*a))
                if radius <= x < self.w-radius and radius*.32+1 <= y < self.h-radius*.32-1:
                    center, px = y*self.stride+x*4, self.px
                    for delta,bright in ring_offsets(radius,self.stride):
                        off = center+delta
                        color = colors[bright]
                        if px[off+3] < color[3]:
                            px[off:off+4] = color
                else:
                    for dx,dy,bright in ring(radius):
                        self.point(x+dx,y+dy,colors[bright])
            if age < .55:
                z = age/.55
                for j in range(7):
                    self.point(x+round((40+4*j)*cos(j*2.4)*z),
                               y-round((20+j*3)*4*z*(1-z)),ink(WHITE,int(240*(1-z))))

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
            def pt(h,v):
                return ((1 if i!=1 else -1)*(h*cos(a)-v*sin(a))*s*self.scale,
                        (h*sin(a)+v*cos(a))*s*self.scale)
            nose,tail,fold = pt(39,-4),pt(-13,4),pt(-16,17*roll)
            for tri,c in (([nose,pt(-32,-24*roll),tail],(194,218,245)),
                          ([nose,tail,fold],(103,146,201)),([nose,pt(-5,9),fold],(71,106,164)),
                          ([nose,pt(-22,5),pt(-5,13*roll)],(239,244,254))):
                self.spans(round(x*self.sx),round(y*self.sy),polygon(tri,ink(c,int(135+114*s))))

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
