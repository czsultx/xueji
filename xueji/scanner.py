"""An explicit, cancellable scan. No database changes until it finishes."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import math
import os
from pathlib import Path
import stat
import time
import xml.etree.ElementTree as ET

try:
    from pymediainfo import MediaInfo
except ImportError:  # pragma: no cover - optional in minimal Python environments
    MediaInfo = None

from .paths import normalize_relative

VIDEO_EXTENSIONS = frozenset('.mp4 .mkv .avi .mov .wmv .flv .webm .m4v .ts .mts .m2ts .mpg .mpeg .rm .rmvb .3gp .vob .ogv'.split())


class ScanCancelled(Exception):
    pass


@dataclass(frozen=True)
class ScanEntry:
    relative_path: str
    size: int
    modified: float
    duration: float = 0
    width: int = 0
    height: int = 0


def _nonneg_float(value):
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) and number >= 0 else 0.0


def _nonneg_int(value):
    try:
        number = int(float(value or 0))
    except (TypeError, ValueError):
        return 0
    return number if number >= 0 else 0


def media_entry(path, relative, size, modified):
    if MediaInfo is None:
        return ScanEntry(relative, size, modified)
    try:
        info = MediaInfo.parse(str(path), parse_speed=0.1)
        video = next(iter(info.video_tracks), None)
        general = next(iter(info.general_tracks), None)
        raw_duration = getattr(general, 'duration', 0) or getattr(video, 'duration', 0) or 0
        duration = _nonneg_float(raw_duration) / 1000.0
        width = _nonneg_int(getattr(video, 'width', 0))
        height = _nonneg_int(getattr(video, 'height', 0))
        return ScanEntry(relative, size, modified, duration, width, height)
    except (RuntimeError, OSError, ValueError, TypeError, ET.ParseError):
        return ScanEntry(relative, size, modified)


class ScanResult(list):
    """List-compatible snapshot including empty directories."""
    def __init__(self, entries, folders, skipped=0):
        super().__init__(entries)
        self.folders = tuple(folders)
        self.skipped = skipped


def scan(root, cancelled=lambda: False, progress=lambda count: None, cached_media=None):
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError('资料源不可用，请接入硬盘并确认根目录。存档没有修改。')
    result = []
    uncached = []
    folders = []
    skipped = 0
    cache = cached_media or {}
    pending = [(str(root), '')]
    last_report = time.monotonic()
    reparse_flag = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
    while pending:
        if cancelled():
            raise ScanCancelled('已取消扫描，原存档保持不变。')
        directory, rel_prefix = pending.pop()
        try:
            scanner = os.scandir(directory)
        except (PermissionError, OSError):
            if not rel_prefix:
                raise
            skipped += 1
            continue
        with scanner as entries:
            for entry in entries:
                if cancelled():
                    raise ScanCancelled('已取消扫描，原存档保持不变。')
                try:
                    info = entry.stat(follow_symlinks=False)
                except (PermissionError, OSError):
                    skipped += 1
                    continue
                # Skip symlinks, Windows junctions and other reparse points.
                if entry.is_symlink() or (getattr(info, 'st_file_attributes', 0) & reparse_flag):
                    continue
                raw_rel = f'{rel_prefix}/{entry.name}' if rel_prefix else entry.name
                if entry.is_dir(follow_symlinks=False):
                    try:
                        rel = normalize_relative(raw_rel)
                    except ValueError:
                        skipped += 1
                        continue
                    pending.append((entry.path, rel))
                    folders.append(rel)
                elif entry.is_file(follow_symlinks=False) and os.path.splitext(entry.name)[1].lower() in VIDEO_EXTENSIONS:
                    try:
                        rel = normalize_relative(raw_rel)
                    except ValueError:
                        skipped += 1
                        continue
                    cached = cache.get((rel.casefold(), info.st_size, info.st_mtime))
                    if cached is not None:
                        result.append(ScanEntry(rel, info.st_size, info.st_mtime, *cached))
                        total_seen = len(result) + len(uncached)
                        now = time.monotonic()
                        if total_seen % 25 == 0 or now - last_report >= 0.25:
                            progress(total_seen)
                            last_report = now
                    else:
                        uncached.append((entry.path, rel, info.st_size, info.st_mtime))
    if uncached:
        workers = min(4, max(1, (os.cpu_count() or 2) // 2), len(uncached))
        if workers <= 1 or MediaInfo is None:
            for path_str, rel, size, mod in uncached:
                if cancelled():
                    raise ScanCancelled('已取消扫描，原存档保持不变。')
                result.append(media_entry(path_str, rel, size, mod))
                now = time.monotonic()
                if len(result) % 25 == 0 or now - last_report >= 0.25:
                    progress(len(result))
                    last_report = now
        else:
            def _probe(item):
                if cancelled():
                    return None
                path_str, rel, size, mod = item
                return media_entry(path_str, rel, size, mod)

            pool = ThreadPoolExecutor(max_workers=workers)
            aborted = False
            try:
                futures = [pool.submit(_probe, item) for item in uncached]
                for fut in as_completed(futures):
                    if cancelled():
                        aborted = True
                        raise ScanCancelled('已取消扫描，原存档保持不变。')
                    entry_obj = fut.result()
                    if entry_obj is not None:
                        result.append(entry_obj)
                    now = time.monotonic()
                    if len(result) % 25 == 0 or now - last_report >= 0.25:
                        progress(len(result))
                        last_report = now
            except BaseException:
                aborted = True
                raise
            finally:
                pool.shutdown(wait=not aborted, cancel_futures=aborted)
    if cancelled():
        raise ScanCancelled('已取消扫描，原存档保持不变。')
    if not root.is_dir():
        raise FileNotFoundError('扫描期间硬盘已断开，原存档保持不变。')
    return ScanResult(sorted(result, key=lambda entry: entry.relative_path.casefold()), sorted(folders, key=str.casefold), skipped=skipped)
