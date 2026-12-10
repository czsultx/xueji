"""Read-only video decoding. FFmpeg writes WebP/PNG bytes to stdout, never to disk."""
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
WEBP_MAX_WIDTH, WEBP_MAX_HEIGHT = 320, 180
MAX_IMAGE_BYTES = 512 * 1024
_ALLOWED_CHUNKS = frozenset((
    b'pHYs', b'tEXt', b'gAMA', b'sRGB', b'cHRM',
    b'cICP', b'iCCP', b'mDCv', b'cLLi',
))
_ALLOWED_WEBP_CHUNKS = frozenset((
    b'VP8 ', b'VP8L', b'VP8X', b'ALPH',
    b'ICCP', b'EXIF', b'XMP ', b'ANIM', b'ANMF',
))
_FFMPEG_CACHE = {}


class ThumbnailCancelled(Exception):
    pass


def find_ffmpeg():
    frozen = bool(getattr(sys, 'frozen', False))
    cache_key = (frozen, getattr(sys, '_MEIPASS', None))
    cached = _FFMPEG_CACHE.get(cache_key)
    if cached is not None:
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


def is_png(data):
    """Return True if data begins with a valid PNG file signature."""
    return isinstance(data, (bytes, bytearray, memoryview)) and bytes(data[:8]) == b'\x89PNG\r\n\x1a\n'


def is_webp(data):
    """Return True if data begins with a RIFF/WEBP container header."""
    if not isinstance(data, (bytes, bytearray, memoryview)) or len(data) < 12:
        return False
    head = bytes(data[:12])
    return head[:4] == b'RIFF' and head[8:12] == b'WEBP'


def thumbnail_mime(data):
    """Return the HTTP Content-Type for cached thumbnail bytes (WebP or PNG)."""
    return 'image/webp' if is_webp(data) else 'image/png'


def validate_webp(data):
    """Validate WebP RIFF structure, bitstream chunk headers, and maximum dimensions."""
    if not isinstance(data, bytes) or not 20 <= len(data) <= MAX_IMAGE_BYTES:
        raise ValueError('缩略图数据无效。')
    if data[:4] != b'RIFF' or data[8:12] != b'WEBP':
        raise ValueError('缩略图必须是 WebP 图片。')
    riff_size = struct.unpack('<I', data[4:8])[0]
    if riff_size + 8 != len(data):
        raise ValueError('缩略图数据不完整。')
    offset = 12
    dims = None
    has_bitstream = False
    while offset < len(data):
        if offset + 8 > len(data):
            raise ValueError('缩略图数据不完整。')
        fourcc = data[offset:offset + 4]
        chunk_len = struct.unpack('<I', data[offset + 4:offset + 8])[0]
        payload = offset + 8
        padded_end = payload + chunk_len + (chunk_len & 1)
        if chunk_len <= 0 or payload + chunk_len > len(data) or padded_end > len(data):
            raise ValueError('缩略图损坏。')
        if fourcc not in _ALLOWED_WEBP_CHUNKS:
            raise ValueError('缩略图包含不支持的数据块。')
        if fourcc == b'VP8X':
            if chunk_len < 10:
                raise ValueError('缩略图损坏。')
            w = int.from_bytes(data[payload + 4:payload + 7], 'little') + 1
            h = int.from_bytes(data[payload + 7:payload + 10], 'little') + 1
            dims = dims or (w, h)
        elif fourcc == b'VP8 ':
            if chunk_len < 10 or data[payload + 3:payload + 6] != b'\x9d\x01\x2a':
                raise ValueError('缩略图损坏。')
            w = struct.unpack('<H', data[payload + 6:payload + 8])[0] & 0x3FFF
            h = struct.unpack('<H', data[payload + 8:payload + 10])[0] & 0x3FFF
            if not (1 <= w <= WEBP_MAX_WIDTH and 1 <= h <= WEBP_MAX_HEIGHT):
                raise ValueError('缩略图尺寸或格式不正确。')
            dims = dims or (w, h)
            has_bitstream = True
        elif fourcc == b'VP8L':
            if chunk_len < 5 or data[payload] != 0x2F:
                raise ValueError('缩略图损坏。')
            bits = struct.unpack('<I', data[payload + 1:payload + 5])[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            if not (1 <= w <= WEBP_MAX_WIDTH and 1 <= h <= WEBP_MAX_HEIGHT):
                raise ValueError('缩略图尺寸或格式不正确。')
            dims = dims or (w, h)
            has_bitstream = True
        offset = padded_end
    if not has_bitstream or dims is None:
        raise ValueError('缩略图数据不完整。')
    if not (1 <= dims[0] <= WEBP_MAX_WIDTH and 1 <= dims[1] <= WEBP_MAX_HEIGHT):
        raise ValueError('缩略图尺寸或格式不正确。')


def validate_thumbnail(data):
    """Validate either a PNG or WebP thumbnail payload."""
    if is_png(data):
        validate_png(data)
        return
    if is_webp(data):
        validate_webp(data)
        return
    raise ValueError('缩略图必须是 PNG 或 WebP 图片。')


def _spawn_ffmpeg(build_cmd):
    executable = find_ffmpeg()
    try:
        return subprocess.Popen(
            build_cmd(executable),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except FileNotFoundError:
        _FFMPEG_CACHE.clear()
        executable = find_ffmpeg()
        return subprocess.Popen(
            build_cmd(executable),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )


def to_tk_png(data):
    """Return Tk-compatible PNG bytes from a cached PNG or WebP thumbnail without disk I/O."""
    if not isinstance(data, bytes):
        raise ValueError('缩略图数据无效。')
    if is_png(data):
        return data
    if not is_webp(data):
        raise ValueError('缩略图必须是 PNG 或 WebP 图片。')
    proc = _spawn_ffmpeg(lambda exe: [
        str(exe), '-hide_banner', '-loglevel', 'error', '-nostdin',
        '-protocol_whitelist', 'pipe', '-f', 'webp_pipe', '-i', 'pipe:0',
        '-frames:v', '1', '-threads', '1',
        '-vf', f'scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=0x20343e',
        '-pix_fmt', 'rgb24', '-f', 'image2pipe', '-c:v', 'png', 'pipe:1',
    ])
    try:
        output, _ = proc.communicate(input=data, timeout=6)
    except Exception:
        if proc.poll() is None:
            proc.kill()
            try:
                proc.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        raise
    if proc.returncode != 0 or not output:
        raise ValueError('无法转换 WebP 缩略图。')
    return output


def extract_frame(path, cancelled=lambda: False, timeout=12, *, still=False, duration=None, fmt='webp'):
    if cancelled():
        raise ThumbnailCancelled()
    if fmt not in ('webp', 'png'):
        raise ValueError(f'不支持的缩略图格式: {fmt}')
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError('视频暂不可用，请接入资料硬盘。')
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
        if fmt == 'png':
            encode_args = [
                '-vf', f'scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=0x20343e',
                '-pix_fmt', 'rgb24', '-f', 'image2pipe', '-c:v', 'png', 'pipe:1',
            ]
        else:
            encode_args = [
                '-vf', f'scale={WEBP_MAX_WIDTH}:{WEBP_MAX_HEIGHT}:force_original_aspect_ratio=decrease',
                '-f', 'webp', '-c:v', 'libwebp', '-quality', '80', '-compression_level', '4', 'pipe:1',
            ]

        def _make_cmd(executable):
            return [
                str(executable), '-hide_banner', '-loglevel', 'error', '-nostdin',
                '-protocol_whitelist', 'file,pipe', *input_args,
                '-map', '0:v:0', '-frames:v', '1', '-an', '-sn', '-threads', '1',
                *encode_args,
            ]

        executable = find_ffmpeg()
        try:
            process = subprocess.Popen(
                _make_cmd(executable), stdin=stdin_mode, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except FileNotFoundError:
            _FFMPEG_CACHE.clear()
            executable = find_ffmpeg()
            process = subprocess.Popen(
                _make_cmd(executable), stdin=stdin_mode, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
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
                if fmt == 'png':
                    validate_png(output)
                else:
                    validate_webp(output)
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


def run_thumbnail_batch(jobs, save_fn=None, *, cancelled=lambda: False, on_progress=None, max_workers=None,
                        save_batch_fn=None, batch_size=25):
    """Run FFmpeg thumbnail extraction concurrently and persist via save_batch_fn or save_fn on caller thread."""
    if not jobs:
        return 0, 0
    if save_fn is None and save_batch_fn is None:
        raise TypeError('run_thumbnail_batch requires save_fn or save_batch_fn')
    workers = max_workers or min(4, max(1, (os.cpu_count() or 2) // 2), len(jobs))
    batch_limit = max(1, int(batch_size))
    saved = 0
    skipped = 0
    done = 0
    pending = []

    def _flush():
        nonlocal saved, skipped
        if not pending:
            return
        if save_batch_fn is not None:
            batch_saved = int(save_batch_fn(pending))
            saved += batch_saved
            skipped += len(pending) - batch_saved
        else:
            for item_job, item_img in pending:
                if save_fn(item_job, item_img):
                    saved += 1
                else:
                    skipped += 1
        pending.clear()

    def _record(job, img):
        nonlocal skipped
        if img is None:
            skipped += 1
            return
        if save_batch_fn is not None:
            pending.append((job, img))
            if len(pending) >= batch_limit:
                _flush()
        elif save_fn(job, img):
            nonlocal saved
            saved += 1
        else:
            skipped += 1

    def _work(job):
        try:
            return job, extract_job_frame(job, cancelled=cancelled), None
        except ThumbnailCancelled as exc:
            return job, None, exc
        except Exception:
            return job, None, None

    if workers <= 1:
        try:
            for job in jobs:
                if cancelled():
                    break
                if on_progress:
                    on_progress(done, saved, skipped, job['name'])
                _, img, err = _work(job)
                if isinstance(err, ThumbnailCancelled) or cancelled():
                    break
                _record(job, img)
                done += 1
                if on_progress:
                    on_progress(done, saved, skipped, job['name'])
        finally:
            _flush()
        return saved, skipped

    pool = ThreadPoolExecutor(max_workers=workers)
    was_cancelled = False
    try:
        futures = [pool.submit(_work, job) for job in jobs]
        for fut in as_completed(futures):
            if cancelled():
                was_cancelled = True
                break
            job, img, err = fut.result()
            if isinstance(err, ThumbnailCancelled) or cancelled():
                was_cancelled = True
                break
            _record(job, img)
            done += 1
            if on_progress:
                on_progress(done, saved, skipped, job['name'])
    finally:
        _flush()
        if was_cancelled or cancelled():
            pool.shutdown(wait=False, cancel_futures=True)
        else:
            pool.shutdown(wait=True)
    return saved, skipped
