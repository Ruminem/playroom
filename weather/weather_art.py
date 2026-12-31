"""Pre-rendered Weather sprites. Rows are premultiplied BGRA, never desktop data."""
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import mmap
import struct
import zlib

ART = Path(__file__).with_name("classic_assets") / "weather-art.bin"
SHA256 = "c56bd80a55a8656edf459d1f08ee38b82e19b3815e1248511c73bd0b316188fd"
ROW = struct.Struct("<hhH")


@lru_cache(maxsize=1)
def archive():
    with ART.open("rb") as f:
        data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    if hashlib.sha256(data).hexdigest() != SHA256:
        data.close()
        raise ValueError("Incorrect Weather artwork")
    start, = struct.unpack_from("<I", data, len(data)-4)
    return data, json.loads(zlib.decompress(data[start:-4]))


@lru_cache(maxsize=768)
def read(key):
    # The verified index maps a pose to one compressed sprite, not a whole scene.
    data, index = archive()
    pos, length = index[key]
    raw = zlib.decompress(data[pos:pos+length])
    width, = struct.unpack_from("<H", raw)
    rows = []
    pos = 2
    while pos < len(raw):
        x, y, n = ROW.unpack_from(raw, pos)
        pos += ROW.size
        if pos+n > len(raw):
            raise ValueError("Incomplete Weather sprite")
        rows.append((x, y, raw[pos:pos+n]))
        pos += n
    return width, tuple(rows)


def spans(key):
    return read(key)[1]


def sprite(key):
    width, rows = read(key)
    return width, [(x, data) for x, _, data in rows]


@lru_cache(maxsize=128)
def plane(i, height, angle, scale):
    key = f"a{i}.{height}.{angle}"
    if key not in archive()[1]:
        # Intermediate pitches on non-reference aspect ratios use the nearest pose.
        for d in (1, -1, 2, -2, 3, -3):
            key = f"a{i}.{height}.{angle+d}"
            if key in archive()[1]:
                break
    rows = spans(key)
    if scale == 1:
        return rows
    result = []
    for x, y, data in rows:
        top, bottom = round(y*scale), round((y+1)*scale)
        left, right = round(x*scale), round((x+len(data)//4)*scale)
        if top == bottom or left == right:
            continue
        pixels = memoryview(data).cast("I")
        line = bytearray((right-left)*4)
        target = memoryview(line).cast("I")
        for j in range(len(target)):
            k = int((j+.5)/scale)
            target[j] = pixels[min(k,len(pixels)-1)]
        result.extend((left, row, line) for row in range(top,bottom))
    return result


if __name__ == "__main__":
    _, index = archive()
    for size in (6, 8, 10, 12):
        for hue in range(3):
            for spread in range(1, 6):
                for angle in range(24):
                    assert spans(f"m{hue}.{angle}.{spread}.{size}")
    for i, size in enumerate((1, .71, .43)):
        for scale in (.65, 1, 1.5, 2):
            for angle in (-90, -43, 0, 43, 90):
                assert plane(i, round(41*.64*size), angle, scale)
    for key in index:
        for x, y, row in spans(key):
            if key.startswith("r"):
                assert len(row) == int(key[1:])
            else:
                assert len(row)%4 == 0
                assert all(max(row[j:j+3]) <= row[j+3] for j in range(0,len(row),4))
    print("Weather artwork verified", len(index))
