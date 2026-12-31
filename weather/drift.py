# SPDX-License-Identifier: Apache-2.0
"""Pointer scenes in board coordinates. One simulation tick is 1/60 second."""
from functools import lru_cache
from math import atan2, cos, exp, hypot, pi, sin, tau
from random import Random
from types import SimpleNamespace

COUNTS = {"moths": 40, "crystal": 50, "stardust": 566}


@lru_cache(maxsize=1)
def glass():
    import base64
    import zlib
    from crystal_data import DATA
    raw = zlib.decompress(base64.b64decode(DATA))
    atlas = {}
    offset = 0
    for n in range(4, 49, 2):
        rows = []
        for y in range(n):
            row = raw[offset:offset+4*n]
            offset += 4*n
            start = next(i for i in range(n) if row[4*i+3])
            rows.append((start-n//2, y-n//2, row[4*start:4*(n-start)]))
        atlas[n] = rows
    assert offset == len(raw)
    return atlas


@lru_cache(maxsize=1152)
def wings(hue, angle, spread, size):
    from ambient import ink, polygon, glow_rows
    a = angle*pi/12
    k = size/10
    def shape(side, pts, color, alpha):
        coords = [(x*side*spread*.2*k, y*k) for x,y in pts]
        return polygon([(x*cos(a)-y*sin(a), x*sin(a)+y*cos(a)) for x,y in coords],
                       ink(color, alpha))
    color = ((255,240,196),(255,194,116),(168,241,239))[hue]
    rows = list(glow_rows(4, 5, color))
    for side in (-1,1):
        rows += shape(side, [(0,1),(9,1),(10,5),(8,9),(5,9),(2,6)],color,167)
        rows += shape(side, [(0,0),(4,-6),(12,-11),(16,-11),(17,-8),(14,-1),
                             (9,2),(3,2)],color,219)
        rows += shape(side, [(2,0),(14,-8),(6,-1)],(255,255,234),221)
        rows += shape(side, [(9,-5),(11,-7),(12,-5),(11,-4)],(163,103,67),152)
    rows += shape(1,[(-1,-5),(1,-5),(1,5),(0,7),(-1,4)],(125,82,54),225)
    return rows


class Drift:
    def __init__(self, kind, w, h):
        self.kind, self.w, self.h = kind, w, h
        self.rng = rng = Random(8107)
        self.items, self.bits = [], []
        self.prev = None
        self.speed = self.clock = self.carry = 0
        for i in range(COUNTS[kind]):
            x,y = rng.random()*w, rng.random()*h
            self.items.append(SimpleNamespace(x=x,y=y,ax=x,ay=y,p=rng.random()*tau,
                              s=rng.uniform(.52,1.17),vx=0.,vy=0.,cool=0))

    def frame(self, board, dt, amount, cursor):
        from ambient import glow_rows, GOLD, WHITE
        if not amount:
            self.prev = None
            self.speed = 0
            self.bits.clear()
            return
        active = self.items[:max(1,round(len(self.items)*amount/100))]
        self.carry += min(dt,.1)*60
        ticks = int(self.carry+1e-8)
        self.carry -= ticks
        start = self.prev
        for j in range(ticks):
            pos = cursor
            if start and cursor:
                pos = tuple(a+(b-a)*(j+1)/ticks for a,b in zip(start,cursor))
            self.tick(active,pos)
        for i,a in enumerate(active):
            x,y = round(a.x),round(a.y)
            if self.kind == "crystal":
                scale = min(1,(50-a.cool)/25)
                if scale > 0:
                    board.spans(x,y,glass()[max(4,2*round(17*a.s*scale))])
            elif self.kind == "moths":
                angle = round(atan2(a.vy,a.vx)*12/pi+6)%24
                spread = 1+round(4*abs(cos(self.clock*10+a.p)))
                board.spans(x,y,wings(i%3,angle,spread,6+2*round((a.s-.52)*4)))
            else:
                level = round(8+4*sin(a.p+self.clock*2))
                board.spans(x,y,glow_rows(2 if i%3==0 else 1,level,GOLD if i%4 else WHITE))
        for x,y,u,v,life,size in self.bits:
            board.spans(round(x),round(y),glass()[max(4,2*round(size*life/2))])

    def tick(self, active, pos):
        self.clock += 1/60
        t = self.clock
        mx = my = 0
        if pos and self.prev:
            mx,my = pos[0]-self.prev[0],pos[1]-self.prev[1]
            # Bound impulses across discontinuities between monitors.
            scale = min(1,45/max(1,hypot(mx,my)))
            mx,my = mx*scale,my*scale
        self.prev = pos
        self.speed = speed = self.speed*.75+hypot(mx,my)*.25 if pos else 0
        m = min(1,speed/3.5)
        for a in active:
            dx,dy = (a.x-pos[0],a.y-pos[1]) if pos else (4000,4000)
            r = max(.1,hypot(dx,dy))
            nx,ny = dx/r,dy/r
            a.cool = max(0,a.cool-1)
            if self.kind == "moths":
                damp = .935
                fx = .11*sin(t*2.1+a.p)+.003*(a.ax-a.x)
                fy = .12*cos(t*2.5+a.p)+.003*(a.ay-a.y)
                if r < 365 and not a.cool:
                    if speed > 10:
                        a.vx += nx*10+mx*.23
                        a.vy += ny*10+my*.23
                        a.cool = 48
                    else:
                        f = (52+a.s*39-r)*.006
                        fx += nx*f-ny*.32
                        fy += ny*f+nx*.32
            elif self.kind == "crystal":
                damp = .981
                fx,fy = .015*sin(t+a.p),-.008*a.s
                if r < 21*a.s+26 and not a.cool:
                    a.vx,a.vy = nx*4+mx*.45,ny*4+my*.45
                    a.cool = 25
                    if speed > 7:
                        a.cool = 75
                        for k in range(9):
                            h = tau*k/9
                            self.bits.append([a.x,a.y,cos(h)*(2+self.rng.random()*3)+mx*.22,
                                              sin(h)*4+my*.22,1,self.rng.uniform(4,11)])
            else:
                damp = .939
                w = exp(-r*r/69400) if pos else 0
                fx = .016*sin(a.p+t)+.00043*(a.ax-a.x)
                fy = .018*cos(a.p+t)+.00043*(a.ay-a.y)
                fx += w*(m*(-nx*1.43-ny*.76+mx*.085)+(1-m)*nx*.54)
                fy += w*(m*(-ny*1.43+nx*.76+my*.085)+(1-m)*ny*.54)
            a.vx,a.vy = (a.vx+fx)*damp,(a.vy+fy)*damp
            a.x += a.vx
            a.y += a.vy
            if self.kind == "crystal":
                a.x = (a.x+22)%(self.w+44)-22
                a.y = (a.y+22)%(self.h+44)-22
        for q in self.bits:
            q[0] += q[2]
            q[1] += q[3]
            q[2] *= .97
            q[3] = q[3]*.97+.054
            q[4] -= .019
        if self.bits:
            self.bits = [q for q in self.bits if q[4] > .08]
