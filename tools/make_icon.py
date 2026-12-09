"""Create our code-drawn multi-size book/play application icon using only the stdlib."""
from pathlib import Path
import struct
import zlib

ICON_SIZES = (16, 32, 48, 64, 256)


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


def _render_icon_png(size):
    pixels = bytearray()
    scale = size / 64.0
    radius = 8.0 * scale
    for y in range(size):
        # Normalized coordinate in [0, 64)
        ny = (y + 0.5) / scale
        for x in range(size):
            nx = (x + 0.5) / scale
            color = (20, 125, 112, 255)
            # Rounded outer corners
            if ((nx < 8.0 and ny < 8.0 and (nx - 8.0) ** 2 + (ny - 8.0) ** 2 > 64.0)
                    or (nx > 56.0 and ny < 8.0 and (nx - 56.0) ** 2 + (ny - 8.0) ** 2 > 64.0)
                    or (nx < 8.0 and ny > 56.0 and (nx - 8.0) ** 2 + (ny - 56.0) ** 2 > 64.0)
                    or (nx > 56.0 and ny > 56.0 and (nx - 56.0) ** 2 + (ny - 56.0) ** 2 > 64.0)):
                color = (0, 0, 0, 0)
            else:
                if 14.0 <= nx <= 50.0 and 13.0 <= ny <= 51.0:
                    color = (240, 249, 245, 255)
                if 18.0 <= nx <= 21.0 and 13.0 <= ny <= 51.0:
                    color = (161, 213, 198, 255)
                if 28.0 <= nx <= 42.5 and abs(ny - 31.5) <= (42.5 - nx) * 0.78:
                    color = (20, 125, 112, 255)
            pixels.extend(color)
    return png(size, size, pixels)


def make_icon(destination, sizes=ICON_SIZES):
    images = [(sz, _render_icon_png(sz)) for sz in sizes]
    header = struct.pack('<3H', 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = []
    blobs = []
    for sz, data in images:
        dim = 0 if sz >= 256 else sz
        entries.append(struct.pack('<4B2H2I', dim, dim, 0, 0, 1, 32, len(data), offset))
        blobs.append(data)
        offset += len(data)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(header + b''.join(entries) + b''.join(blobs))


if __name__ == '__main__':
    make_icon(Path(__file__).resolve().parents[1] / 'assets' / 'app.ico')
