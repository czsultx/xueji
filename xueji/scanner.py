"""An explicit, cancellable scan. No database changes until it finishes."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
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

from .paths import has_reparse_component, is_reparse_point, normalize_relative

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


def dedupe_folder_paths(folders):
    """Normalize and remove duplicate or nested descendant folder paths."""
    normalized = []
    seen = set()
    for raw in folders or ():
        text = str(raw or '').strip()
        if not text:
            continue
        rel = normalize_relative(text.rstrip('/\\'))
        key = rel.casefold()
        if key not in seen:
            seen.add(key)
            normalized.append(rel)
    normalized.sort(key=lambda p: (p.count('/'), p.casefold()))
    kept = []
    kept_cf = []
    for rel in normalized:
        rel_cf = rel.casefold()
        if any(rel_cf == p or rel_cf.startswith(p + '/') for p in kept_cf):
            continue
        kept.append(rel)
        kept_cf.append(rel_cf)
    return sorted(kept, key=str.casefold)


def resolve_source_folder(root, raw_path):
    """Resolve an absolute or relative folder path inside root, returning '' for root itself."""
    root_p = Path(root)
    if not root_p.is_dir():
        raise FileNotFoundError('资料源不可用，请接入硬盘并确认根目录。')
    root_res = root_p.resolve(strict=True)
    text = str(raw_path or '').strip()
    if not text:
        return ''
    cand = Path(text)
    if cand.is_absolute():
        if is_reparse_point(cand):
            raise ValueError('不支持扫描符号链接或目录联接。')
        try:
            target = cand.resolve(strict=True)
        except OSError as exc:
            raise FileNotFoundError(f'目标文件夹不存在：{cand}') from exc
        if not target.is_dir():
            raise ValueError('请选择有效的文件夹，而不是文件。')
        if not target.is_relative_to(root_res):
            raise ValueError('所选文件夹不在当前资料源根目录内。')
        if target == root_res:
            return ''
        rel = normalize_relative(target.relative_to(root_res).as_posix())
        if has_reparse_component(root_res, rel):
            raise ValueError('目标文件夹路径包含符号链接或目录联接，无法扫描。')
        return rel

    if text in ('/', '\\'):
        return normalize_relative(text)
    rel = normalize_relative(text.rstrip('/\\'))
    if has_reparse_component(root_res, rel):
        raise ValueError('目标文件夹路径包含符号链接或目录联接，无法扫描。')
    try:
        target = (root_res / rel).resolve(strict=True)
    except OSError as exc:
        raise FileNotFoundError(f'文件夹不存在：{rel}') from exc
    if not target.is_relative_to(root_res) or not target.is_dir():
        raise ValueError(f'不是有效的文件夹：{rel}')
    return rel


def discover_new_folders(root, known_folders, *, base_folder='', top_level_only=False, cancelled=lambda: False):
    """Fast directory-only walk discovering unarchived folders without touching video files."""
    root_p = Path(root)
    if not root_p.is_dir():
        raise FileNotFoundError('资料源不可用，请接入硬盘并确认根目录。')
    base_text = str(base_folder or '').strip()
    base_norm = normalize_relative(base_text.rstrip('/\\')) if base_text else ''
    if base_norm:
        if has_reparse_component(root_p, base_norm):
            raise ValueError('起始文件夹包含符号链接或目录联接，无法检测。')
        start_dir = root_p / base_norm
        if not start_dir.is_dir():
            raise FileNotFoundError(f'文件夹不存在：{base_norm}')
    else:
        start_dir = root_p

    known_cf = set()
    for kf in known_folders or ():
        try:
            norm_kf = normalize_relative(kf)
        except ValueError:
            continue
        parts = norm_kf.split('/')
        known_cf.update('/'.join(parts[:i]).casefold() for i in range(1, len(parts) + 1))

    discovered = []
    skipped = 0
    pending = [(str(start_dir), base_norm)]
    reparse_flag = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
    while pending:
        if cancelled():
            raise ScanCancelled('已取消检测。')
        directory, rel_prefix = pending.pop()
        try:
            scanner = os.scandir(directory)
        except (PermissionError, OSError):
            if directory == str(start_dir):
                raise
            skipped += 1
            continue
        with scanner as entries:
            for entry in entries:
                if cancelled():
                    raise ScanCancelled('已取消检测。')
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    info = entry.stat(follow_symlinks=False)
                except (PermissionError, OSError):
                    skipped += 1
                    continue
                if entry.is_symlink() or (getattr(info, 'st_file_attributes', 0) & reparse_flag):
                    continue
                raw_rel = f'{rel_prefix}/{entry.name}' if rel_prefix else entry.name
                try:
                    rel = normalize_relative(raw_rel)
                except ValueError:
                    skipped += 1
                    continue
                if rel.casefold() not in known_cf:
                    discovered.append(rel)
                elif not top_level_only:
                    pending.append((entry.path, rel))

    return {
        'folders': sorted(discovered, key=str.casefold),
        'skipped': skipped,
        'base_folder': base_norm,
        'top_level_only': bool(top_level_only),
    }


def scan_subfolders(root, folders, *, cached_media=None, cancelled=lambda: False,
                    progress=lambda count, folder='': None):
    """Scan only the specified relative folders under root without touching sibling folders."""
    root_p = Path(root)
    if not root_p.is_dir():
        raise FileNotFoundError('资料源不可用，请接入硬盘并确认根目录。存档没有修改。')
    clean_folders = dedupe_folder_paths(folders)
    if not clean_folders:
        return []
    for rel in clean_folders:
        if has_reparse_component(root_p, rel):
            raise ValueError(f'文件夹包含符号链接或目录联接，无法扫描：{rel}')
        if not (root_p / rel).is_dir():
            raise FileNotFoundError(f'文件夹不可用或已不存在：{rel}')

    cache = cached_media or {}
    results = []
    completed = 0
    for rel in clean_folders:
        if cancelled():
            raise ScanCancelled('已取消扫描，原存档保持不变。')
        prefix_cf = rel.casefold() + '/'
        plen = len(prefix_cf)
        scoped_cache = {
            (r_cf[plen:], size, mod): info
            for (r_cf, size, mod), info in cache.items()
            if r_cf.startswith(prefix_cf)
        }
        snap = scan(
            root_p / rel,
            cancelled=cancelled,
            progress=lambda count, _r=rel, _base=completed: progress(_base + count, _r),
            cached_media=scoped_cache,
        )
        prefixed_entries = [replace(e, relative_path=f'{rel}/{e.relative_path}') for e in snap]
        prefixed_folders = [rel] + [f'{rel}/{p}' for p in snap.folders]
        results.append((rel, ScanResult(prefixed_entries, prefixed_folders, skipped=snap.skipped)))
        completed += len(prefixed_entries)
        progress(completed, rel)
    return results
