#!/usr/bin/env python3
"""Render a flat illustration: an innocent orange cat beside a toppled mug.

Pure standard library. Draws at 2x supersampling with scanline span fills,
then box-downsamples to 1024x1024 and encodes a PNG with zlib/struct.
"""
import math
import os
import struct
import zlib

SS = 2                 # supersampling factor
SIZE = 1024            # final image is SIZE x SIZE
W = SIZE * SS


class Canvas:
    def __init__(self):
        self.px = bytearray(W * W * 3)

    def _span(self, y, x0, x1, rgb):
        if y < 0 or y >= W:
            return
        x0 = max(0, x0)
        x1 = min(W - 1, x1)
        if x1 < x0:
            return
        i = (y * W + x0) * 3
        n = x1 - x0 + 1
        self.px[i:i + n * 3] = bytes(rgb) * n

    def fill(self, rgb):
        self.px[:] = bytes(rgb) * (W * W)

    def vgradient(self, y_top, y_bot, c_top, c_bot):
        """Vertical gradient band, coordinates in final-image units."""
        ya, yb = int(y_top * SS), int(y_bot * SS)
        for y in range(max(0, ya), min(W, yb)):
            t = (y - ya) / max(1, yb - ya)
            rgb = tuple(round(c_top[k] + (c_bot[k] - c_top[k]) * t)
                        for k in range(3))
            self._span(y, 0, W - 1, rgb)

    def rect(self, x, y, w, h, rgb):
        for yy in range(int(y * SS), int((y + h) * SS)):
            self._span(yy, int(x * SS), int((x + w) * SS) - 1, rgb)

    def ellipse(self, cx, cy, rx, ry, rgb, rot=0.0):
        """Filled (possibly rotated) ellipse via per-row quadratic solve."""
        cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
        cr, sr = math.cos(rot), math.sin(rot)
        # implicit form a x^2 + b xy + c y^2 + d x + e y + f <= 0, centred
        a = (cr / rx) ** 2 + (sr / ry) ** 2
        b = 2 * cr * sr * (1 / rx ** 2 - 1 / ry ** 2)
        c = (sr / rx) ** 2 + (cr / ry) ** 2
        reach = math.hypot(rx, ry) + 2
        for yy in range(int(cy - reach), int(cy + reach) + 1):
            dy = yy - cy
            # a dx^2 + (b dy) dx + (c dy^2 - 1) = 0
            qb = b * dy
            qc = c * dy * dy - 1.0
            disc = qb * qb - 4 * a * qc
            if disc < 0:
                continue
            root = math.sqrt(disc)
            x0 = cx + (-qb - root) / (2 * a)
            x1 = cx + (-qb + root) / (2 * a)
            self._span(yy, math.ceil(x0), math.floor(x1), rgb)

    def circle(self, cx, cy, r, rgb):
        self.ellipse(cx, cy, r, r, rgb)

    def poly(self, pts, rgb):
        """Scanline polygon fill; pts in final-image units."""
        pts = [(x * SS, y * SS) for x, y in pts]
        ys = [p[1] for p in pts]
        for yy in range(int(min(ys)), int(max(ys)) + 1):
            yc = yy + 0.5
            hits = []
            for i in range(len(pts)):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % len(pts)]
                if (y1 <= yc < y2) or (y2 <= yc < y1):
                    hits.append(x1 + (yc - y1) * (x2 - x1) / (y2 - y1))
            hits.sort()
            for i in range(0, len(hits) - 1, 2):
                self._span(yy, math.ceil(hits[i]), math.floor(hits[i + 1]), rgb)

    def line(self, x1, y1, x2, y2, width, rgb):
        """Thick line segment with round caps."""
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length * width / 2, dx / length * width / 2
        self.poly([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
                   (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)], rgb)
        self.circle(x1, y1, width / 2, rgb)
        self.circle(x2, y2, width / 2, rgb)

    def stroke(self, pts, width, rgb):
        for i in range(len(pts) - 1):
            self.line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                      width, rgb)

    def tapered(self, pts, w0, w1, rgb):
        """Stamp circles along a path, radius easing w0 -> w1 (a tail)."""
        total = sum(math.hypot(pts[i + 1][0] - pts[i][0],
                               pts[i + 1][1] - pts[i][1])
                    for i in range(len(pts) - 1)) or 1.0
        done = 0.0
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            seg = math.hypot(x2 - x1, y2 - y1)
            steps = max(2, int(seg / 4))
            for s in range(steps + 1):
                t = s / steps
                r = (w0 + (w1 - w0) * ((done + seg * t) / total)) / 2
                self.circle(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, r, rgb)
            done += seg

    def blob(self, cx, cy, rx, ry, wobble, rgb, seed=0.0):
        """Wobbly closed blob (a puddle) from a modulated ellipse outline."""
        pts = []
        for i in range(72):
            ang = i / 72 * 2 * math.pi
            k = 1.0 + wobble * math.sin(3 * ang + seed) \
                + 0.6 * wobble * math.sin(5 * ang + seed * 2.7)
            pts.append((cx + rx * k * math.cos(ang),
                        cy + ry * k * math.sin(ang)))
        self.poly(pts, rgb)

    def to_png_bytes(self):
        """Box-downsample SS x SS and encode as a PNG."""
        src, out = self.px, bytearray(SIZE * SIZE * 3)
        stride = W * 3
        for y in range(SIZE):
            r0 = (2 * y) * stride
            r1 = r0 + stride
            o = y * SIZE * 3
            for x in range(SIZE):
                i = x * 6
                j = o + x * 3
                out[j] = (src[r0 + i] + src[r0 + i + 3] +
                          src[r1 + i] + src[r1 + i + 3]) >> 2
                out[j + 1] = (src[r0 + i + 1] + src[r0 + i + 4] +
                              src[r1 + i + 1] + src[r1 + i + 4]) >> 2
                out[j + 2] = (src[r0 + i + 2] + src[r0 + i + 5] +
                              src[r1 + i + 2] + src[r1 + i + 5]) >> 2
        raw = bytearray()
        row = SIZE * 3
        for y in range(SIZE):
            raw.append(0)
            raw += out[y * row:(y + 1) * row]

        def chunk(tag, data):
            return (struct.pack(">I", len(data)) + tag + data +
                    struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

        ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
                chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
                chunk(b"IEND", b""))


# palette: warm kitchen
WALL_T = (250, 228, 196)
WALL_B = (243, 205, 160)
COUNTER = (176, 116, 72)
COUNTER_D = (150, 94, 56)
SHADOW = (196, 146, 96)
FUR = (240, 150, 62)
FUR_D = (214, 116, 40)
CREAM = (255, 240, 218)
PINK = (244, 150, 150)
INK = (52, 36, 30)
MUG = (204, 64, 54)
MUG_D = (170, 46, 40)
COFFEE = (96, 54, 32)
COFFEE_L = (140, 88, 52)


def draw_cat(cv):
    # tail held high behind the left side, striped tip
    cv.tapered([(262, 790), (178, 770), (148, 655), (172, 540), (228, 472)],
               60, 38, FUR)
    cv.tapered([(212, 488), (228, 472)], 40, 38, FUR_D)
    cv.tapered([(166, 566), (172, 540)], 47, 45, FUR_D)
    # body: pear shape, haunches
    cv.ellipse(400, 680, 185, 190, FUR)
    cv.ellipse(400, 790, 215, 110, FUR)
    # chest bib
    cv.ellipse(400, 700, 105, 150, CREAM)
    # back stripes
    for (x, y, ang) in [(268, 600, 0.5), (252, 680, 0.2), (532, 600, -0.5),
                        (548, 680, -0.2)]:
        cv.ellipse(x, y, 42, 13, FUR_D, rot=ang)
    # front legs + paws
    cv.ellipse(345, 800, 42, 95, FUR)
    cv.ellipse(455, 800, 42, 95, FUR)
    cv.ellipse(345, 888, 52, 26, CREAM)
    cv.ellipse(455, 888, 52, 26, CREAM)
    # one paw raised in protest ("wasn't me")
    cv.line(520, 640, 605, 545, 62, FUR)
    cv.circle(612, 535, 40, CREAM)
    for dx in (-18, 0, 18):
        cv.line(612 + dx, 508, 612 + dx, 528, 6, PINK)
    # ears
    cv.poly([(285, 330), (300, 185), (395, 265)], FUR)
    cv.poly([(515, 330), (500, 185), (405, 265)], FUR)
    cv.poly([(308, 300), (318, 222), (372, 268)], PINK)
    cv.poly([(492, 300), (482, 222), (428, 268)], PINK)
    # head
    cv.ellipse(400, 400, 168, 150, FUR)
    cv.ellipse(400, 468, 105, 72, CREAM)          # muzzle
    # forehead stripes
    for dx in (-52, 0, 52):
        cv.ellipse(400 + dx, 282, 13, 34, FUR_D)
    # cheek stripes
    cv.ellipse(252, 430, 34, 11, FUR_D, rot=0.25)
    cv.ellipse(548, 430, 34, 11, FUR_D, rot=-0.25)
    # huge innocent eyes, pupils glancing away from the mug (up-left)
    for ex in (332, 468):
        cv.circle(ex, 398, 46, (255, 255, 255))
        cv.circle(ex - 13, 384, 23, INK)
        cv.circle(ex - 20, 376, 8, (255, 255, 255))
    # raised brows
    cv.stroke([(292, 338), (332, 324), (372, 338)], 9, FUR_D)
    cv.stroke([(428, 338), (468, 324), (508, 338)], 9, FUR_D)
    # nose + tiny "o" mouth
    cv.poly([(382, 452), (418, 452), (400, 472)], PINK)
    cv.ellipse(400, 502, 15, 19, INK)
    # whiskers
    for (x1, y1, x2, y2) in [(300, 462, 185, 440), (302, 486, 195, 492),
                             (500, 462, 615, 440), (498, 486, 605, 492)]:
        cv.line(x1, y1, x2, y2, 6, (255, 252, 245))


def draw_mug_and_spill(cv):
    # coffee puddle spreading from the mug mouth toward the cat
    cv.blob(700, 872, 215, 62, 0.16, COFFEE, seed=1.3)
    cv.blob(655, 858, 120, 34, 0.2, COFFEE_L, seed=4.1)
    for (x, y, r) in [(520, 905, 14), (575, 928, 10), (905, 905, 12),
                      (855, 935, 8), (488, 868, 8)]:
        cv.ellipse(x, y, r, r * 0.55, COFFEE)
    # mug on its side: mouth (ellipse) facing left, body running right
    cv.poly([(742, 742), (905, 762), (905, 858), (742, 878)], MUG)
    cv.ellipse(905, 810, 26, 48, MUG_D)            # base rim
    cv.ellipse(742, 810, 34, 68, MUG_D)            # mouth rim
    cv.ellipse(742, 810, 24, 56, COFFEE)           # coffee inside mouth
    # handle arc on the upper side, ends tucked into the body
    pts = []
    for i in range(25):
        ang = math.pi * (0.02 + 0.96 * i / 24)
        pts.append((838 + 46 * math.cos(ang), 756 - 44 * math.sin(ang)))
    cv.stroke(pts, 22, MUG_D)
    # cream stripe + highlight on the body
    cv.poly([(790, 748), (826, 752), (826, 868), (790, 872)], CREAM)
    cv.ellipse(862, 792, 30, 12, (232, 120, 108), rot=0.12)
    # a drip running from the mouth into the puddle
    cv.line(726, 852, 700, 880, 16, COFFEE)


def render():
    cv = Canvas()
    cv.vgradient(0, 1024, WALL_T, WALL_B)
    # window with morning light, upper right
    cv.rect(690, 70, 260, 330, (255, 246, 224))
    cv.rect(706, 86, 228, 298, (188, 222, 232))
    cv.circle(872, 168, 42, (255, 214, 110))
    cv.rect(812, 86, 14, 298, (255, 246, 224))
    cv.rect(706, 224, 228, 14, (255, 246, 224))
    # hanging pans / shelf hint, upper left
    cv.rect(60, 150, 240, 16, COUNTER_D)
    for x in (105, 180, 255):
        cv.line(x, 166, x, 196, 7, INK)
        cv.circle(x, 238, 40, (120, 128, 138))
        cv.circle(x, 238, 30, (150, 158, 168))
    # counter
    cv.rect(0, 700, 1024, 324, COUNTER)
    cv.rect(0, 700, 1024, 18, COUNTER_D)
    for y in (790, 880, 962):
        cv.rect(0, y, 1024, 6, COUNTER_D)
    # soft shadows
    cv.ellipse(405, 905, 250, 42, SHADOW)
    cv.ellipse(800, 892, 165, 34, SHADOW)
    draw_cat(cv)
    draw_mug_and_spill(cv)
    return cv


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "entry.png")
    with open(path, "wb") as fh:
        fh.write(render().to_png_bytes())
    print(path)


if __name__ == "__main__":
    main()
