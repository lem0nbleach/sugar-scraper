"""Generate sugarScraper.ico with no third-party dependencies."""

from __future__ import annotations

import struct
from pathlib import Path

SIZE = 256
SUPERSAMPLE = 4
SIZES = (16, 32, 48, 64, 128, 256)
STOPS = (
    (0.00, (254, 218, 117)),
    (0.35, (250, 126, 30)),
    (0.70, (214, 41, 118)),
    (1.00, (150, 47, 191)),
)


def gradient(t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    for index in range(len(STOPS) - 1):
        left_t, left_c = STOPS[index]
        right_t, right_c = STOPS[index + 1]
        if left_t <= t <= right_t:
            f = (t - left_t) / (right_t - left_t)
            return tuple(int(left_c[i] + (right_c[i] - left_c[i]) * f) for i in range(3))
    return STOPS[-1][1]


def in_rounded_rect(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> bool:
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    if x0 + r <= x <= x1 - r or y0 + r <= y <= y1 - r:
        return True
    cx = x0 + r if x < x0 + r else x1 - r
    cy = y0 + r if y < y0 + r else y1 - r
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def pixel(x: int, y: int) -> tuple[int, int, int, int]:
    total = SIZE * SUPERSAMPLE
    margin = 16 * SUPERSAMPLE
    if not in_rounded_rect(
        x,
        y,
        margin,
        margin,
        total - margin,
        total - margin,
        56 * SUPERSAMPLE,
    ):
        return (0, 0, 0, 0)

    color = gradient((x + y) / (2 * total))

    if 112 * SUPERSAMPLE <= x <= 144 * SUPERSAMPLE and 60 * SUPERSAMPLE <= y <= 142 * SUPERSAMPLE:
        return (255, 255, 255, 255)

    if 132 * SUPERSAMPLE <= y <= 196 * SUPERSAMPLE:
        fraction = (y - 132 * SUPERSAMPLE) / (64 * SUPERSAMPLE)
        half = (180 * SUPERSAMPLE - 76 * SUPERSAMPLE) / 2 * (1 - fraction)
        center = (76 * SUPERSAMPLE + 180 * SUPERSAMPLE) / 2
        if abs(x - center) <= half:
            return (255, 255, 255, 255)

    if 88 * SUPERSAMPLE <= x <= 168 * SUPERSAMPLE and 208 * SUPERSAMPLE <= y <= 222 * SUPERSAMPLE:
        return (255, 255, 255, 255)

    return (*color, 255)


def render_master() -> list[list[tuple[int, int, int, int]]]:
    rows = []
    for y in range(SIZE):
        row = []
        for x in range(SIZE):
            red = green = blue = alpha = 0
            for dy in range(SUPERSAMPLE):
                for dx in range(SUPERSAMPLE):
                    pr, pg, pb, pa = pixel(x * SUPERSAMPLE + dx, y * SUPERSAMPLE + dy)
                    red += pr * pa
                    green += pg * pa
                    blue += pb * pa
                    alpha += pa
            if alpha:
                row.append(
                    (
                        red // alpha,
                        green // alpha,
                        blue // alpha,
                        alpha // (SUPERSAMPLE * SUPERSAMPLE),
                    )
                )
            else:
                row.append((0, 0, 0, 0))
        rows.append(row)
    return rows


def resize(
    rows: list[list[tuple[int, int, int, int]]],
    target: int,
) -> list[list[tuple[int, int, int, int]]]:
    scale = SIZE / target
    output = []
    for y in range(target):
        start_y = int(y * scale)
        end_y = max(start_y + 1, int((y + 1) * scale))
        row = []
        for x in range(target):
            start_x = int(x * scale)
            end_x = max(start_x + 1, int((x + 1) * scale))
            red = green = blue = alpha = 0
            count = 0
            for sy in range(start_y, end_y):
                for sx in range(start_x, end_x):
                    pr, pg, pb, pa = rows[sy][sx]
                    red += pr * pa
                    green += pg * pa
                    blue += pb * pa
                    alpha += pa
                    count += 1
            if alpha:
                row.append(
                    (
                        red // alpha,
                        green // alpha,
                        blue // alpha,
                        alpha // count,
                    )
                )
            else:
                row.append((0, 0, 0, 0))
        output.append(row)
    return output


def bmp_image(rows: list[list[tuple[int, int, int, int]]], size: int) -> bytes:
    xor = bytearray()
    for y in range(size - 1, -1, -1):
        for x in range(size):
            red, green, blue, alpha = rows[y][x]
            xor += bytes((blue, green, red, alpha))

    row_bytes = ((size + 31) // 32) * 4
    mask = bytearray()
    for y in range(size - 1, -1, -1):
        row = bytearray(row_bytes)
        for x in range(size):
            if rows[y][x][3] < 128:
                row[x // 8] |= 1 << (7 - (x % 8))
        mask += row

    header = struct.pack(
        "<IiiHHIIiiII",
        40,
        size,
        size * 2,
        1,
        32,
        0,
        len(xor) + len(mask),
        0,
        0,
        0,
        0,
    )
    return header + bytes(xor) + bytes(mask)


def write_ico(path: Path, master: list[list[tuple[int, int, int, int]]]) -> None:
    images = []
    for size in SIZES:
        rows = master if size == SIZE else resize(master, size)
        images.append((size, bmp_image(rows, size)))

    offset = 6 + 16 * len(images)
    entries = bytearray()
    data = bytearray()
    for size, image in images:
        entries += struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size,
            0 if size >= 256 else size,
            0,
            0,
            1,
            32,
            len(image),
            offset,
        )
        data += image
        offset += len(image)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<HHH", 0, 1, len(images)) + bytes(entries) + bytes(data))


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    master = render_master()
    write_ico(root / "installer" / "assets" / "sugarScraper.ico", master)
    write_ico(root / "sugarscraper" / "assets" / "sugarScraper.ico", master)
    print("wrote installer/assets/sugarScraper.ico")
    print("wrote sugarscraper/assets/sugarScraper.ico")


if __name__ == "__main__":
    main()
