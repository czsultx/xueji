"""Create our code-drawn book/play application icon using only the stdlib."""
from pathlib import Path
import struct
import zlib


def png(width, height, pixels):
    expected = width * height * 4
    if width <= 0 or height <= 0 or len(pixels) != expected:
        raise ValueError(f'Invalid RGBA buffer length: got {len(pixels)}, expected {expected}')

    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data) & 0xffffffff)

    raw = b''.join(b'\x00' + pixels[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return (
        b'\x89PNG\r\n\x1a\n'
        + chunk(b'IHDR', struct.pack('!2I5B', width, height, 8, 6, 0, 0, 0))
        + chunk(b'IDAT', zlib.compress(raw))
        + chunk(b'IEND', b'')
    )


def make_icon(destination):
    size = 64
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            color = (20, 125, 112, 255)
            if ((x < 8 and y < 8 and (x - 8) ** 2 + (y - 8) ** 2 > 64)
                    or (x > 55 and y < 8 and (x - 55) ** 2 + (y - 8) ** 2 > 64)
                    or (x < 8 and y > 55 and (x - 8) ** 2 + (y - 55) ** 2 > 64)
                    or (x > 55 and y > 55 and (x - 55) ** 2 + (y - 55) ** 2 > 64)):
                color = (0, 0, 0, 0)
            if 14 <= x <= 49 and 13 <= y <= 50:
                color = (240, 249, 245, 255)
            if 18 <= x <= 20 and 13 <= y <= 50:
                color = (161, 213, 198, 255)
            if 28 <= x <= 42 and abs(y - 31) <= (42 - x) * .78:
                color = (20, 125, 112, 255)
            pixels.extend(color)
    data = png(size, size, pixels)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(
        struct.pack('<3H', 0, 1, 1)
        + struct.pack('<4B2H2I', size, size, 0, 0, 1, 32, len(data), 22)
        + data
    )


if __name__ == '__main__':
    make_icon(Path(__file__).resolve().parents[1] / 'assets' / 'app.ico')
