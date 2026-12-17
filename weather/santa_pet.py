# SPDX-License-Identifier: Apache-2.0
"""Optional private Santa sprite pack for the Windows Weather overlay.

Assets are not shipped with Weather. The base pack contains a standing pose
and run loop; the optional second pack contains a one-shot run-to-stop clip.
"""
import random
import struct
import zlib

import pet

ASSET_NAME = "santa-karina.pet"
HEADER = struct.Struct("<7sHHBB")
MAGIC = b"KRPET1\0"
SETTLE_NAME = "santa-settle.pet"
IDLE_NAME = "santa-idle.pet"
IDLE_MAGIC = b"KRIDL1\0"
B_IDLE_NAME = "santa-b-idle.pet"
B_TURN_NAME = "santa-b-turn.pet"
B_TURN_MAGIC = b"KRTUR1\0"
DANCE_NAME = "santa-original-dance.pet"
DANCE_MAGIC = b"KRDAN1\0"
SETTLE_MAGIC = b"KRMTN1\0"
# Closest pose in the installed 27-frame run to this verified clip's first frame.
SETTLE_ENTRY = 18  # zero-based within the run cycle (not the standing pose)
BRAKE_TIME = 0.45


def load_asset(path, signature=MAGIC, include_stand=True, max_frames=48):
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("Santa sprite pack is too large")
    contents = path.read_bytes()
    magic, width, height, fps, count = HEADER.unpack_from(contents)
    if magic != signature or not (32 <= width <= 192 and 32 <= height <= 224
                              and 12 <= fps <= 30 and 4 <= count <= max_frames):
        raise ValueError("Unrecognized Santa sprite pack")
    size = width * height * 4
    budget = size * (count + include_stand)
    d = zlib.decompressobj()
    raw = d.decompress(contents[HEADER.size:], budget + 1)
    if len(raw) != budget or not d.eof or d.unused_data:
        raise ValueError("Invalid Santa frame data")
    return width, height, fps, tuple(raw[i:i + size] for i in range(0, budget, size))


def runs(raw, width, height, mirror=False):
    """Scan once. Transparent pixels are omitted; opaque spans are copied in one go."""
    all_rows = []
    for y in range(height):
        row = raw[y * width * 4:(y + 1) * width * 4]
        if mirror:
            row = b"".join(row[i:i+4] for i in range(len(row) - 4, -1, -4))
        x = 0
        while x < width:
            alpha = row[x * 4 + 3]
            if not alpha:
                x += 1
                continue
            solid = alpha == 255
            start = x
            x += 1
            while x < width and row[x*4+3] and (row[x*4+3] == 255) == solid:
                x += 1
            all_rows.append((y, start, row[start*4:x*4], solid))
    return all_rows


def blend(px, stride, width, height, x, y, rows):
    """Premultiplied source-over, clipped on all four sides."""
    for dy, sx, span, solid in rows:
        yy, xx = y + dy, x + sx
        if not 0 <= yy < height:
            continue
        left, right = max(0, xx), min(width, xx + len(span)//4)
        if left >= right:
            continue
        offset = yy * stride + left * 4
        n = (right - left) * 4
        start = (left - xx) * 4
        src = span[start:start+n]
        if solid:
            px[offset:offset+n] = src
            continue
        dst = px[offset:offset+n]
        result = bytearray(n)
        for i in range(0, n, 4):
            inv = 255 - src[i+3]
            for ch in range(4):
                j = i + ch
                result[j] = src[j] + (dst[j]*inv + 127)//255
        px[offset:offset+n] = result


def make_pet(path):
    width, height, fps, frames = load_asset(path)
    run_count = len(frames) - 1
    settle_frames = ()
    try:
        sw, sh, sfps, candidate = load_asset(path.with_name(SETTLE_NAME), SETTLE_MAGIC, False)
        if (sw, sh, sfps, len(candidate), run_count) == (width, height, fps, 36, 27):
            settle_frames = candidate
    except (OSError, ValueError, struct.error, zlib.error):
        pass
    settle_first = len(frames)
    frames += settle_frames
    settle_duration = len(settle_frames) / fps
    stand_frame = len(frames) - 1 if settle_frames else 0
    idle_first = len(frames)
    idle_frames = ()
    try:
        iw, ih, ifps, candidate = load_asset(path.with_name(IDLE_NAME), IDLE_MAGIC, False, 96)
        if (iw, ih, ifps) == (width, height, fps) and 60 <= len(candidate) <= 96:
            idle_frames = candidate
    except (OSError, ValueError, struct.error, zlib.error):
        pass
    turn_frames = ()
    try:
        tw, th, tf, turn = load_asset(path.with_name(B_TURN_NAME), B_TURN_MAGIC, False, 48)
        iw, ih, ifps, b_idle = load_asset(path.with_name(B_IDLE_NAME), IDLE_MAGIC, False, 96)
        if settle_frames and (tw, th, tf) == (iw, ih, ifps) == (width, height, fps) and 60 <= len(b_idle) <= 96:
            turn_frames, idle_frames = turn, b_idle
    except (OSError, ValueError, struct.error, zlib.error):
        pass
    frames += idle_frames
    turn_first = len(frames)
    frames += turn_frames
    dance_first = len(frames)
    dance = ()
    try:
        dw, dh, df, action = load_asset(path.with_name(DANCE_NAME), DANCE_MAGIC, False, 154)
        if (dw, dh, df) == (width, height, fps) and idle_frames and not turn_frames and 48 <= len(action) <= 154:
            dance = action
    except (OSError, ValueError, struct.error, zlib.error):
        pass
    frames += dance
    turn_duration = len(turn_frames) / fps
    if turn_frames or dance:
        stand_frame = idle_first
    # Prepare transition spans up front so the first playback doesn't allocate on each new frame.
    sprites = {(i, right): runs(frames[i], width, height, not right)
               for i in range(settle_first, idle_first) for right in (True, False)}

    class Santa(pet.Pet):
        W, H = width, height
        FLOAT = 1.0
        raster_santa = True
        dance_ready = bool(dance)
        margin = 28
        air = 0.0
        FALL = (pet.GRAVITY, 900)

        def __init__(self, room, rng=random):
            self.width, self.rng = room, rng
            self.x = rng.uniform(0, max(0, room-self.W))
            self.right = self.x < room * 0.5
            self.state, self.since, self.until = "stand", None, 0
            self.last_frame = stand_frame
            self.stop_at = None
            self.dance_pending = False
            self.stop_x = self.x
            self.stop_v = 0.0
            self.at = None
            self.ground = None
            self.held = None

        def go(self, state, now):
            valid = (("run", "stand") + (("settle",) if settle_frames else ()) +
                     (("turn_in", "turn_out") if turn_frames else ()) + (("dance",) if dance else ()))
            self.state = state if state in valid else "stand"
            self.since, self.stop_at = now, None
            if self.state == "settle":
                duration = settle_duration
            elif self.state in ("turn_in", "turn_out"):
                duration = turn_duration
            elif self.state == "dance":
                duration = len(dance) / fps
            elif self.state == "stand" and turn_frames:
                duration = 2 * len(idle_frames) / fps  # Exit at the idle loop seam.
            else:
                duration = self.rng.uniform(*((2.6, 5.2) if self.state == "run" else
                                              (5.0, 8.0) if idle_frames else (2.0, 4.0)))
            self.until = now + duration

        def request_dance(self, now):
            if dance and not self.held and not self.air and self.state != "dance":
                self.dance_pending = True

        def grab(self, now, dx, dy):
            self.dance_pending = False
            super().grab(now, dx, dy)

        def startle(self, now):
            self.dance_pending = False
            if self.state != "run":
                self.go("run", now)

        def bury(self):
            # A tall character simply follows taskbar geometry, without a cut-off peek pose.
            self.ground = None

        def follow(self, want, dt, now):
            if self.ground is None:
                self.ground = want
            self.ground += max(-480 * dt, min(480 * dt, want - self.ground))
            return self.ground

        def update(self, dt, now, rainy):
            if self.since is None:
                self.go("stand", now)
            room = max(0, self.width - self.W)
            speed = 115 if rainy else 93
            if self.state == "dance":
                if now >= self.until:
                    self.go("stand", now)
                return
            if self.dance_pending and self.state == "stand":
                tick=int(max(0,now-self.since)*fps)
                if tick % len(idle_frames) < 3:
                    self.dance_pending = False
                    self.go("dance",now)
                    return
                self.until=max(self.until,self.since+(tick//len(idle_frames)+1)*len(idle_frames)/fps+3/fps)
            if self.state == "run" and now >= self.until:
                if not settle_frames:
                    self.go("stand", now)
                else:
                    if self.stop_at is None:
                        tick = int(max(0, now - self.since) * fps)
                        lead = (SETTLE_ENTRY - tick % run_count) % run_count
                        self.stop_at = now + lead / fps
                    if now >= self.stop_at:
                        self.stop_x = self.x
                        self.stop_v = speed * (1 if self.right else -1)
                        self.go("settle", now)
            elif self.state == "stand" and now >= self.until:
                self.go("turn_out" if turn_frames else "run", now)
            elif self.state in ("turn_in", "turn_out") and now >= self.until:
                self.go("stand" if self.state == "turn_in" else "run", now)

            if self.state == "settle":
                t = min(max(0, now - self.since), BRAKE_TIME)
                self.x = min(room, max(0, self.stop_x + self.stop_v * t * (1 - t / (2 * BRAKE_TIME))))
                if now >= self.until:
                    self.go("turn_in" if turn_frames else "stand", now)
            elif self.state == "run":
                self.x = min(room, max(0, self.x + speed * dt * (1 if self.right else -1)))
                if self.x in (0, room):
                    self.right = self.x <= 0

        def feet(self):
            a = min(max(0, int(self.x) + self.W//2 - 12), self.width-1)
            return a, min(self.width, a + 24)

        def touches_pixel(self, dx, dy):
            if not (0 <= dx < self.W and 0 <= dy < self.H):
                return False
            if not self.right:
                dx = self.W - 1 - dx
            return frames[self.last_frame][(dy*self.W + dx)*4 + 3] >= 48

        def draw(self, px, stride, height_px, _, ground, now, rainy, floor=None, wet=None):
            x, y = int(self.x), height_px - int(ground) - self.H
            self.at = (x, y)
            self.last_frame = stand_frame
            if not self.held and not self.air:
                tick = int(max(0, now - (self.since if self.since is not None else now)) * fps + 1e-8)
                if self.state == "run":
                    self.last_frame = 1 + tick % run_count
                elif self.state == "settle":
                    self.last_frame = settle_first + min(tick, len(settle_frames) - 1)
                elif self.state in ("turn_in", "turn_out"):
                    turn_step = min(tick, len(turn_frames) - 1)
                    if self.state == "turn_out":
                        turn_step = len(turn_frames) - 1 - turn_step
                    self.last_frame = turn_first + turn_step
                elif self.state == "dance":
                    self.last_frame = dance_first + min(tick,len(dance)-1)
                elif self.state == "stand" and idle_frames:
                    self.last_frame = idle_first + tick % len(idle_frames)
            key = self.last_frame, self.right
            if key not in sprites:
                sprites[key] = runs(frames[key[0]], self.W, self.H, not key[1])
            blend(px, stride, self.width, height_px, x, y, sprites[key])

    return Santa
