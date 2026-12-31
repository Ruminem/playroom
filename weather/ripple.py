"""Depth ripple sprites. Only the transparent Weather buffer is written."""
from functools import lru_cache
from pathlib import Path
from fractions import Fraction
import hashlib
import struct
import zlib

ASSET = Path(__file__).with_name("classic_assets") / "ripple.bin"
DIGEST = "1d16420d6fc6e92e25558493c2304657f663a0de5da7c99fcd1d36e5bbea1117"
INDEX = struct.Struct("<513I")
HEADER = struct.Struct("<hhHH")


@lru_cache(maxsize=1)
def artwork():
    with ASSET.open("rb") as source:
        data = source.read(4805048)
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("Weather ripple artwork does not match this version")
    return INDEX.unpack_from(data), data


@lru_cache(maxsize=64)
def sprite(index, scale):
    offsets, data = artwork()
    start, end = offsets[index:index+2]
    if start == end:
        return None
    x, y, width, height = HEADER.unpack_from(data, start)
    raw = zlib.decompress(data[start+HEADER.size:end])
    if len(raw) != width*height*4:
        raise ValueError("Invalid Weather ripple frame")
    if scale == 1:
        return x, y, width, height, raw

    # Repeat whole premultiplied pixels. Strided copies avoid Python pixel loops.
    ratio = Fraction(scale).limit_denominator(12)
    p, q = ratio.numerator, ratio.denominator
    groups = (width+q-1)//q
    stride = groups*p
    wide = bytearray(stride*height*4)
    dst, src = memoryview(wide).cast("I"), memoryview(raw).cast("I")
    if width % q:
        padded = bytearray(groups*q*height*4)
        for row in range(height):
            pos = row*groups*q*4
            padded[pos:pos+width*4] = raw[row*width*4:(row+1)*width*4]
        src = memoryview(padded).cast("I")
    for col in range(p):
        dst[col::p] = src[int((col+.5)*q/p)::q]
    h = max(1, round(height*scale))
    rows = [min(height-1, int((j+.5)/scale))*stride*4 for j in range(h)]
    return round(x*scale), round(y*scale), stride, h, b"".join(
        wide[pos:pos+stride*4] for pos in rows)


def draw(scene, t, amount, centers):
    gap = 24.5/amount
    previous = []
    for i, (cx, cy) in enumerate(centers):
        age = (t+2.1-i*gap+.26) % (gap*len(centers))-.26
        # Odd drops start a half-frame later at the reference intensity of 60.
        step = round(age*60-(i%2)*.5)
        if not -16 <= step < 112:
            continue
        frame = sprite((i%4)*128+step+16, scene.scale)
        if not frame:
            continue
        dx, dy, width, height, pixels = frame
        x, y = round(cx*scene.sx)+dx, round(cy*scene.sy)+dy
        left, right = max(0,x), min(scene.w,x+width)
        top, bottom = max(0,y), min(scene.h,y+height)
        if left >= right or top >= bottom:
            continue
        overlaps = [(max(left,l),max(top,u),min(right,r),min(bottom,b))
                    for l,u,r,b in previous if l<right and left<r and u<bottom and top<b]
        previous.append((left,top,right,bottom))
        size = (right-left)*4
        for row in range(top,bottom):
            src = ((row-y)*width+left-x)*4
            dst = row*scene.stride+left*4
            line = pixels[src:src+size]
            if overlaps:
                line = bytearray(line)
                for l,u,r,b in overlaps:
                    if u <= row < b:
                        for j in range((l-left)*4,(r-left)*4,4):
                            if line[j+3] < scene.px[dst+j+3]:
                                line[j:j+4] = scene.px[dst+j:dst+j+4]
            scene.px[dst:dst+size] = line

if __name__ == "__main__":
    import ambient

    def sample(cursor):
        board = ambient.Scene("ripples", 1280, 720)
        buf = bytearray(1280*720*4)
        board.frame(memoryview(buf), 5120, 104/60, 60, cursor)
        crop = b"".join(buf[(y*1280+292)*4:(y*1280+608)*4] for y in range(350,460))
        return hashlib.sha256(crop).hexdigest()

    assert sample(None) == sample((450,405)) == "f0a7874e21ee4b913e186f39b2c2f1d61d4d4099849a35cc1ce628ee9291ff6d"
    for scale in (.65, 1, 1.5, 2):
        dx, dy, w, h, data = sprite(128+16+9, scale)
        assert len(data) == w*h*4 and any(data)
    print("Ripple frame, pointer independence and scaling passed")
