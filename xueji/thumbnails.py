"""Read-only video decoding. FFmpeg writes PNG bytes to stdout, never to disk."""
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time
import zlib

WIDTH, HEIGHT = 256, 144
MAX_IMAGE_BYTES = 512 * 1024


class ThumbnailCancelled(Exception):
    pass


def find_ffmpeg():
    if getattr(sys, 'frozen', False):
        bundled = Path(sys._MEIPASS) / 'bin' / 'ffmpeg.exe'
        if bundled.is_file():
            return bundled
    project = Path(__file__).resolve().parents[1]
    candidates = sorted((project / '.build' / 'media-packages' / 'imageio_ffmpeg' / 'binaries').glob('ffmpeg*.exe'))
    if candidates:
        return candidates[0]
    installed = shutil.which('ffmpeg')
    if installed:
        return Path(installed)
    raise FileNotFoundError('未找到视频缩略图组件，请使用完整的新版 EXE。')


def validate_png(data):
    if not isinstance(data, bytes) or not 45 <= len(data) <= MAX_IMAGE_BYTES:
        raise ValueError('缩略图数据无效。')
    if data[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR':
        raise ValueError('缩略图必须是 PNG 图片。')
    width, height, depth, color, compression, filtering, interlace = struct.unpack('>IIBBBBB', data[16:29])
    if (width, height) != (WIDTH, HEIGHT) or depth != 8 or color not in (2, 6) or compression or filtering or interlace:
        raise ValueError('缩略图尺寸或格式不正确。')
    if zlib.crc32(data[12:29]) & 0xffffffff != struct.unpack('>I', data[29:33])[0]:
        raise ValueError('缩略图损坏。')
    offset, compressed, ended = 33, bytearray(), False
    while offset + 12 <= len(data):
        length = struct.unpack('>I', data[offset:offset+4])[0]
        end = offset + 12 + length
        if end > len(data):
            raise ValueError('缩略图数据不完整。')
        kind = data[offset+4:offset+8]
        payload = data[offset+8:end-4]
        if zlib.crc32(data[offset+4:end-4]) & 0xffffffff != struct.unpack('>I', data[end-4:end])[0]:
            raise ValueError('缩略图损坏。')
        if kind == b'IDAT':
            compressed.extend(payload)
        elif kind == b'IEND':
            ended = length == 0 and end == len(data)
            break
        elif kind not in (b'pHYs', b'tEXt', b'gAMA', b'sRGB', b'cHRM'):
            raise ValueError('缩略图包含不支持的数据块。')
        offset = end
    stride = WIDTH * (3 if color == 2 else 4) + 1
    try:
        decoder = zlib.decompressobj()
        pixels = decoder.decompress(compressed, stride * HEIGHT + 1)
    except zlib.error as exc:
        raise ValueError('缩略图像素损坏。') from exc
    if (not ended or not decoder.eof or decoder.unused_data or len(pixels) != stride * HEIGHT
            or any(pixels[row * stride] > 4 for row in range(HEIGHT))):
        raise ValueError('缩略图像素不完整。')


def extract_frame(path, cancelled=lambda: False, timeout=12, *, still=False):
    if cancelled():
        raise ThumbnailCancelled()
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError('视频暂不可用，请接入资料硬盘。')
    executable = find_ffmpeg()
    for seek in (('0',) if still else ('5', '0')):
        if cancelled():
            raise ThumbnailCancelled()
        command = [str(executable), '-hide_banner', '-loglevel', 'error', '-nostdin',
                   '-protocol_whitelist', 'file,pipe', '-ss', seek, '-i', str(path),
                   '-map', '0:v:0', '-frames:v', '1', '-an', '-sn', '-threads', '1',
                   '-vf', f'scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=0x20343e',
                   '-pix_fmt', 'rgb24', '-f', 'image2pipe', '-c:v', 'png', 'pipe:1']
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        started = time.monotonic()
        try:
            while True:
                if cancelled():
                    raise ThumbnailCancelled()
                if time.monotonic() - started > timeout:
                    raise TimeoutError('提取图片超时，原视频未改动。')
                try:
                    output, _ = process.communicate(timeout=.15)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if cancelled():
                raise ThumbnailCancelled()
            if process.returncode == 0 and output:
                validate_png(output)
                return output
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()
    raise ValueError('未能读取视频画面，可能是格式不支持或文件损坏。')
