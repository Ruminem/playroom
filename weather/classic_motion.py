"""Verified source artwork frames and same-character fallbacks for Weather pets."""
import hashlib
import json
import math
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "classic_assets"
SPECIES = {
    "cat": frozenset(("idle", "walk", "rain_walk", "run", "sit", "sleep", "startle_hop", "pounce")),
    "bird": frozenset(("idle", "hop", "peck", "takeoff", "flight", "landing")),
    "dog": frozenset(("idle", "walk", "rain_walk", "run", "sit", "sleep", "startle_hop", "pounce")),
    "rabbit": frozenset(("idle", "rain_idle", "sniff", "hop", "snow_hop", "escape_hop", "snow_escape_hop")),
    "penguin": frozenset(("idle", "waddle", "rain_waddle", "slide", "startle_hop", "run")),
}
SHARED = frozenset(("held", "fall", "peek", "ledge_up", "ledge_down", "paddle", "dive", "snorkel"))


def motion(pet, now):
    """Return species, clip name, and elapsed time; never changes the state machine."""
    if getattr(pet, "raster_santa", False):
        return None
    species = type(pet).__name__.lower()
    if species not in SPECIES:
        return None
    state = pet.state
    t = max(0.0, now - pet.since)
    if pet.dive is not None:
        key, t = ("snorkel" if pet.snork else "dive"), max(0.0, now - pet.dive)
    elif pet.swam is not None:
        key, t = "paddle", max(0.0, now - pet.swam)
    elif pet.held or pet.air:
        key = "held" if pet.held else "fall"
    elif pet.leap:
        key, t = ("ledge_up" if pet.leap[2] else "ledge_down"), max(0.0, now - pet.leap[0])
    elif pet.under:
        key, t = "peek", max(0.0, now - pet.peek[0]) if pet.peek else 0.0
    elif species == "bird" and state == "fly":
        key = "takeoff" if abs(pet.x - pet.start) < 80 else "landing" if abs(pet.land - pet.x) <= 160 else "flight"
    elif species == "rabbit":
        if state in ("hop", "run"):
            key = ("snow_" if pet.kind == "snow" else "") + ("escape_hop" if state == "run" else "hop")
            # These are the same grounded hop cycle under different physics.
            # Keep the same verified rabbit's body moving when only height/speed changes.
            if key != "hop" and _load("rabbit", key, pet.W, pet.H) is None and rabbit_hop_available(pet):
                key = "hop"
        else:
            key = "rain_idle" if state == "stand" and pet.kind in ("rain", "storm") else "idle" if state == "stand" else state
    elif state == "hop" and species != "bird":
        key = "pounce" if pet.pounce else "startle_hop"
    elif state == "walk" and species == "penguin":
        key = "rain_waddle" if pet.kind in ("rain", "storm") else "waddle"
    elif state == "walk" and pet.kind in ("rain", "storm"):
        key = "rain_walk"
        # The dog has its own true walking poses. Rainy walking already travels
        # at about twice its dry speed; replay the same gait at that cadence.
        # An independently verified rain-specific clip would take precedence.
        if species == "dog" and _load(species, key, pet.W, pet.H) is None and _load(species, "walk", pet.W, pet.H) is not None:
            key, t = "walk", t * pet.RAIN_WALK_RATE
    else:
        key = "idle" if state == "stand" else state
    return species, key, t


@lru_cache(maxsize=1)
def _manifest():
    try:
        m = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        if m.get("version") == 1 and isinstance(m.get("clips"), dict):
            return m["clips"]
    except (OSError, ValueError, AttributeError):
        pass
    return {}


@lru_cache(maxsize=64)
def _load(species, clip, w, h):
    if clip not in SPECIES[species] | SHARED:
        return None
    try:
        m = _manifest()[species + "." + clip]
        src = m["source"]
        # Existing native Veo clips retain their original provenance gate.
        # The dog walk is a separately reviewed, eight-pose generated sprite
        # sheet (not motion interpolated from an idle pose or a slowed run).
        provenance = (src["generator"], src["mode"])
        if m["status"] != "verified" or not (
            provenance == ("Gemini Veo", "extracted_native_frames") or
            (species, clip) == ("dog", "walk") and
            provenance == ("OpenAI ImageGen", "extracted_pose_sheet") and
            src.get("layout") == [4, 2] and m["frame_count"] == 8
        ):
            return None
        if not isinstance(src["sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", src["sha256"]):
            return None
        n, fps = m["frame_count"], m["fps"]
        if m["size"] != [w, h] or type(n) is not int or not 2 <= n <= 300 or not 1 <= fps <= 60:
            return None
        data_path = ROOT / (species + "." + clip + ".rgba")
        size = n * w * h * 4
        if data_path.stat().st_size != size:
            return None
        data = data_path.read_bytes()
        if len(data) != size or hashlib.sha256(data).hexdigest() != m["rgba_sha256"]:
            return None
        size = w * h * 4
        raw = [data[i:i + size] for i in range(0, len(data), size)]
        if len(set(raw)) < 2:
            return None
        mouth = m.get("mouth")
        if clip in ("dive", "snorkel") and not (isinstance(mouth, list) and len(mouth) == 2 and
            all(type(c) is int and 0 <= c < lim for c, lim in zip(mouth, (w, h)))):
            # Bubble emit point must be explicitly measured for aquatic frames.
            return None
        return raw, fps, bool(m.get("loop")), mouth
    except (KeyError, OSError, ValueError, TypeError, OverflowError):
        return None


@lru_cache(maxsize=2048)
def _segments(species, key, w, h, i, right, soaked, tint, strength):
    rgba = _load(species, key, w, h)[0][i]
    return _rgba_segments(rgba, w, h, right, soaked, tint, strength)


def _rgba_segments(rgba, w, h, right, soaked, tint, strength):
    out = []
    for y in range(h):
        xs = list(range(w)) if right else list(reversed(range(w)))
        row = b"".join(rgba[(y*w + x)*4:(y*w + x+1)*4] for x in xs)
        x = 0
        while x < w:
            if row[x * 4 + 3] == 0:
                x += 1
                continue
            lo, data = x, bytearray()
            while x < w and row[x * 4 + 3]:
                r, g, b, a = row[x * 4:x * 4 + 4]
                if soaked:
                    r,g,b = (int(v + (t-v)*strength) for v,t in zip((r,g,b),tint))
                data.extend(((b*a+127)//255,(g*a+127)//255,(r*a+127)//255,a))
                x += 1
            out.append((y, lo*4, bytes(data)))
    return out


def rabbit_hop_available(pet):
    return _load("rabbit", "hop", pet.W, pet.H) is not None


def rabbit_hop_frame(cycle, count):
    """The verified 18-frame source crouches on frame 12; use it as phase zero."""
    p = cycle % 1.
    # Contact / push off / extend / front-paw contact / settle (native frame order).
    anchors = ((0., 0.), (.18, 3.), (.33, 6.), (.52, 10.),
               (.74, 14.), (.87, 16.), (1., 18.))
    for (left, first), (right, last) in zip(anchors, anchors[1:]):
        if p < right:
            k = first + (last-first)*(p-left)/(right-left)
            return (int(count * (12+k)/18 + .000001)) % count
    return int(12 * count / 18)


def rabbit_hop_height(cycle):
    """Feet stay on the floor during anticipation and after front-paw contact."""
    p = (cycle % 1. - .18) / .56
    return 4*p*(1-p) if 0 < p < 1 else 0.


def rabbit_hop_distance(cycle):
    """A continuous hop trajectory with no skating in the crouch or settle poses."""
    whole = math.floor(cycle)
    p = min(1., max(0., (cycle-whole-.16)/.64))
    return whole + p*p*(3-2*p)


@lru_cache(maxsize=2048)
def _frame_mouth(species, key, w, h, i, mx, my):
    # Goggles and the muzzle move by a few pixels over the genuine stroke.
    # Keep the bubble on the closest solid part of the measured muzzle.
    rgba = _load(species, key, w, h)[0][i]
    if rgba[(my*w + mx)*4 + 3] == 255:
        return mx, my
    points = ((dx*dx + dy*dy, my + dy, mx + dx)
              for dy in range(-6, 7) for dx in range(-6, 7)
              if dx*dx + dy*dy <= 36 and 0 <= mx + dx < w and 0 <= my + dy < h
              and rgba[((my+dy)*w + mx+dx)*4 + 3] == 255)
    _, yy, xx = min(points, default=(0, my, mx))
    return xx, yy



def _opaque_anchor(rgba, w, h, target_x, target_y):
    """Return the nearest opaque pixel to a nominal head location."""
    hits = ((dx*dx + dy*dy, yy, xx)
            for yy in range(h) for xx in range(w)
            if rgba[(yy*w + xx)*4 + 3] == 255
            for dx, dy in ((xx-target_x, yy-target_y),))
    best = min(hits, default=None)
    return None if best is None else (best[2], best[1])


@lru_cache(maxsize=96)
def _neutral_rgba(species, native_w, native_h, w, h):
    """Fit one genuine approved idle frame. This pose never advances in time."""
    idle = _load(species, "idle", native_w, native_h)
    if idle is None:
        return None
    source = idle[0][0]
    if (w, h) == (native_w, native_h):
        return source
    scale = min(1., w/native_w, h/native_h)
    dw, dh = max(1, round(native_w*scale)), max(1, round(native_h*scale))
    ox, oy = (w-dw)//2, h-dh
    rgba = bytearray(w*h*4)
    for yy in range(dh):
        sy = min(native_h-1, (yy*native_h)//dh)
        row = b"".join(source[(sy*native_w + sx)*4:(sy*native_w + sx + 1)*4]
                       for sx in ((xx*native_w)//dw for xx in range(dw)))
        dst = ((oy+yy)*w + ox)*4
        rgba[dst:dst + dw*4] = row
    return bytes(rgba)


@lru_cache(maxsize=192)
def _neutral_segments(species, native_w, native_h, w, h, right, tint, strength):
    rgba = _neutral_rgba(species, native_w, native_h, w, h)
    if rgba is None:
        return None
    # A missing water clip stays static too; align any existing effect with
    # visible ink rather than the old sprite's mask coordinate.
    mouth = _opaque_anchor(rgba, w, h, round(w*.73), round(h*.48))
    if mouth is not None and not right:
        mouth = w-1-mouth[0], mouth[1]
    return (_rgba_segments(rgba, w, h, right, False, tint, strength),
            _rgba_segments(rgba, w, h, right, True, tint, strength), mouth)


def uses_neutral_pose(pet, now):
    state = motion(pet, now)
    if state is None:
        return False
    species, key, _ = state
    w, h = pet.dive_size() if pet.dive is not None else (pet.W, pet.H)
    return _load(species, key, w, h) is None and _load(species, "idle", pet.W, pet.H) is not None




def resolve(pet, now, y, wet, soak):
    m = motion(pet, now)
    if m is None:
        return None
    species, key, elapsed = m
    w, h = pet.dive_size() if pet.dive is not None else (pet.W, pet.H)
    clip = _load(species, key, w, h)
    if clip is None:
        tint, strength = soak
        neutral = _neutral_segments(species, pet.W, pet.H, w, h, pet.right, tint, strength)
        if neutral is None:
            return None  # No premium art installed for this species at all.
        dry, submerged, mouth = neutral
        if wet is not None and wet < y + h:
            dry = [b if a[0] + y >= wet else a for a, b in zip(dry, submerged)]
        return dry, mouth if pet.dive is not None else None
    frames, fps, loop, mouth = clip
    i = int(elapsed * fps)
    i = i % len(frames) if loop else min(i, len(frames)-1)
    if species == "rabbit" and key == "hop" and pet.state in pet.JUMP:
        period = pet.JUMP[pet.state][0]
        i = rabbit_hop_frame(elapsed / period, len(frames))
    tint, strength = soak
    dry = _segments(species,key,w,h,i,pet.right,False,tint,strength)
    if wet is not None and wet < y + h:
        submerged = _segments(species,key,w,h,i,pet.right,True,tint,strength)
        dry = [b if a[0] + y >= wet else a for a,b in zip(dry,submerged)]
    if mouth is not None:
        mouth = _frame_mouth(species, key, w, h, i, mouth[0], mouth[1])
        if not pet.right:
            mouth = w-1-mouth[0], mouth[1]
    return dry, mouth
