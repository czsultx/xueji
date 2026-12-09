"""Read-only video decoding. FFmpeg writes PNG bytes to stdout, never to disk."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time
import zlib

from .paths import resolve_video

WIDTH, HEIGHT = 256, 144
MAX_IMAGE_BYTES = 512 * 1024
_ALLOWED_CHUNKS = frozenset((
    b'pHYs', b'tEXt', b'gAMA', b'sRGB', b'cHRM',
    b'cICP', b'iCCP', b'mDCv', b'cLLi',
))
_FFMPEG_CACHE = {}


class ThumbnailCancelled(Exception):
    pass


def find_ffmpeg():
    frozen = bool(getattr(sys, 'frozen', False))
    cache_key = (frozen, getattr(sys, '_MEIPASS', None))
    cached = _FFMPEG_CACHE.get(cache_key)
    if cached is not None and cached.is_file():
        return cached
    if frozen:
        bundled = Path(sys._MEIPASS) / 'bin' / 'ffmpeg.exe'
        if bundled.is_file():
            _FFMPEG_CACHE[cache_key] = bundled
            return bundled
        raise FileNotFoundError('未找到内置视频缩略图组件，请使用完整的学迹程序包。')
    project = Path(__file__).resolve().parents[1]
    for pattern in (
        project / '.build' / 'ffmpeg.exe',
    ):
        if pattern.is_file():
            _FFMPEG_CACHE[cache_key] = pattern
            return pattern
    candidates = sorted((project / '.build' / 'media-packages' / 'imageio_ffmpeg' / 'binaries').glob('ffmpeg*.exe'))
    if candidates:
        _FFMPEG_CACHE[cache_key] = candidates[0]
        return candidates[0]
    installed = shutil.which('ffmpeg')
    if installed:
        found = Path(installed)
        _FFMPEG_CACHE[cache_key] = found
        return found
    raise FileNotFoundError('未找到视频缩略图组件，请使用完整的学迹程序包。')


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
        elif kind not in _ALLOWED_CHUNKS:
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


def extract_frame(path, cancelled=lambda: False, timeout=12, *, still=False, duration=None):
    if cancelled():
        raise ThumbnailCancelled()
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError('视频暂不可用，请接入资料硬盘。')
    executable = find_ffmpeg()
    still_bytes = path.read_bytes() if (still and '%' in str(path)) else None
    if still:
        seeks = ('0',)
    elif duration is not None and 0 < float(duration) < 6.0:
        seeks = ('0',)
    else:
        seeks = ('5', '0')
    for seek in seeks:
        if cancelled():
            raise ThumbnailCancelled()
        if still_bytes is not None:
            input_args = ['-f', 'png_pipe', '-i', 'pipe:0']
            stdin_mode = subprocess.PIPE
        else:
            input_args = ['-ss', seek, '-i', str(path)]
            stdin_mode = subprocess.DEVNULL
        command = [str(executable), '-hide_banner', '-loglevel', 'error', '-nostdin',
                   '-protocol_whitelist', 'file,pipe', *input_args,
                   '-map', '0:v:0', '-frames:v', '1', '-an', '-sn', '-threads', '1',
                   '-vf', f'scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=0x20343e',
                   '-pix_fmt', 'rgb24', '-f', 'image2pipe', '-c:v', 'png', 'pipe:1']
        process = subprocess.Popen(command, stdin=stdin_mode, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        started = time.monotonic()
        pending_input = still_bytes
        try:
            while True:
                if cancelled():
                    raise ThumbnailCancelled()
                if time.monotonic() - started > timeout:
                    raise TimeoutError('提取图片超时，原视频未改动。')
                try:
                    output, _ = process.communicate(input=pending_input, timeout=.15)
                    pending_input = None
                    break
                except subprocess.TimeoutExpired:
                    pending_input = None
                    continue
            if cancelled():
                raise ThumbnailCancelled()
            if process.returncode == 0 and output:
                validate_png(output)
                return output
        finally:
            if process.poll() is None:
                process.kill()
                try:
                    process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
    raise ValueError('未能读取视频画面，可能是格式不支持或文件损坏。')


def extract_job_frame(job, cancelled=lambda: False):
    """Safely resolve a thumbnail job, verify file freshness, and decode one frame."""
    if cancelled():
        raise ThumbnailCancelled()
    try:
        target = resolve_video(job['root'], job['relative_path'])
    except (ValueError, OSError):
        return None
    if not target.is_file():
        return None
    try:
        st = target.stat()
    except OSError:
        return None
    if st.st_size != job['size'] or st.st_mtime != job['modified']:
        return None
    dur = job.get('duration')
    return extract_frame(target, cancelled=cancelled, duration=dur if dur else None)


def run_thumbnail_batch(jobs, save_fn, *, cancelled=lambda: False, on_progress=None, max_workers=None):
    """Run FFmpeg thumbnail extraction concurrently and invoke save_fn(job, img) on the calling thread."""
    if not jobs:
        return 0, 0
    workers = max_workers or min(4, max(1, (os.cpu_count() or 2) // 2), len(jobs))
    saved = 0
    skipped = 0
    done = 0

    def _work(job):
        try:
            return job, extract_job_frame(job, cancelled=cancelled), None
        except ThumbnailCancelled as exc:
            return job, None, exc
        except Exception:
            return job, None, None

    if workers <= 1:
        for job in jobs:
            if cancelled():
                break
            if on_progress:
                on_progress(done, saved, skipped, job['name'])
            _, img, err = _work(job)
            if isinstance(err, ThumbnailCancelled) or cancelled():
                break
            if img is not None and save_fn(job, img):
                saved += 1
            else:
                skipped += 1
            done += 1
            if on_progress:
                on_progress(done, saved, skipped, job['name'])
        return saved, skipped

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_work, job) for job in jobs]
        for fut in as_completed(futures):
            if cancelled():
                for f in futures:
                    f.cancel()
                break
            job, img, err = fut.result()
            if isinstance(err, ThumbnailCancelled) or cancelled():
                for f in futures:
                    f.cancel()
                break
            if img is not None and save_fn(job, img):
                saved += 1
            else:
                skipped += 1
            done += 1
            if on_progress:
                on_progress(done, saved, skipped, job['name'])
    return saved, skipped
