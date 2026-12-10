"""Windows Explorer file clipboard and catalog updates for explicit paste actions."""
from dataclasses import replace
import os
import struct
from pathlib import Path
import pywintypes
import win32clipboard as cb
from win32com.shell import shell, shellcon

from .paths import has_reparse_component, is_reparse_point, normalize_relative
from .scanner import VIDEO_EXTENSIONS, ScanEntry, scan, media_entry

_EFFECT_FORMAT = None


def _drop_effect_format():
    global _EFFECT_FORMAT
    if _EFFECT_FORMAT is None:
        _EFFECT_FORMAT = cb.RegisterClipboardFormat('Preferred DropEffect')
    return _EFFECT_FORMAT


def copy_paths(paths, cut=False):
    paths = [Path(p) for p in paths]
    if not paths or any(not p.exists() for p in paths):
        raise ValueError('文件不可用，请接入资料盘并确认路径。')
    data = struct.pack('<IiiII', 20, 0, 0, 0, 1) + ('\0'.join(map(str, paths)) + '\0\0').encode('utf-16le')
    effect = _drop_effect_format()
    try:
        cb.OpenClipboard()
        try:
            cb.EmptyClipboard()
            cb.SetClipboardData(cb.CF_HDROP, data)
            cb.SetClipboardData(effect, struct.pack('<I', 2 if cut else 1))
        finally:
            cb.CloseClipboard()
    except pywintypes.error as exc:
        raise OSError(f'剪贴板正被其他程序占用，请重试：{exc.strerror or exc}') from exc


def clear_clipboard():
    try:
        cb.OpenClipboard()
        try:
            cb.EmptyClipboard()
        finally:
            cb.CloseClipboard()
    except pywintypes.error:
        pass


def clipboard_files():
    effect = _drop_effect_format()
    try:
        cb.OpenClipboard()
        try:
            if not cb.IsClipboardFormatAvailable(cb.CF_HDROP):
                raise ValueError('剪贴板中没有文件。')
            paths = [Path(p) for p in cb.GetClipboardData(cb.CF_HDROP)]
            cut = cb.IsClipboardFormatAvailable(effect) and int.from_bytes(cb.GetClipboardData(effect)[:4], 'little') == 2
            return paths, cut
        finally:
            cb.CloseClipboard()
    except pywintypes.error as exc:
        raise OSError(f'无法读取剪贴板，请重试：{exc.strerror or exc}') from exc


def _scoped_media_cache(full_cache, dest_prefix):
    """Re-key source-level media_cache relative to a pasted subfolder so scan(target) hits cache."""
    prefix_cf = dest_prefix.casefold() + '/'
    plen = len(prefix_cf)
    scoped = {}
    for (rel_cf, size, mod), info in full_cache.items():
        if rel_cf.startswith(prefix_cf):
            scoped[(rel_cf[plen:], size, mod)] = info
    return scoped


def _single_media_cache(store, sid, rel_path, size, modified):
    row = store.db.execute(
        '''SELECT m.duration, m.width, m.height FROM media_info m
           JOIN videos v ON v.id=m.video_id
           WHERE v.source_id=? AND v.relative_path=? COLLATE NOCASE AND m.size=? AND m.modified=?''',
        (sid, rel_path, size, modified),
    ).fetchone()
    return tuple(row) if row is not None else None


def _prefix_bounds(prefix):
    """Return half-open [prefix, end) bounds for a folder prefix ending in '/'."""
    return prefix, prefix[:-1] + '0'


def catalog_transfer(store, source, target, sid, root, moved):
    source = Path(source).resolve()
    target = Path(target).resolve()
    root = Path(root).resolve()
    dest = normalize_relative(target.relative_to(root).as_posix())
    db = store.db

    # Perform all filesystem scanning and MediaInfo parsing OUTSIDE the SQLite write transaction.
    folders = []
    if target.is_dir():
        scoped_cache = _scoped_media_cache(store.media_cache(sid), dest)
        snapshot = scan(target, cached_media=scoped_cache)
        folders = [dest] + [dest + '/' + p for p in snapshot.folders]
        entries = [replace(e, relative_path=dest + '/' + e.relative_path) for e in snapshot]
    elif target.suffix.lower() in VIDEO_EXTENSIONS:
        st = target.stat()
        cached = _single_media_cache(store, sid, dest, st.st_size, st.st_mtime)
        if cached is not None:
            entries = [ScanEntry(dest, st.st_size, st.st_mtime, *cached)]
        else:
            entries = [media_entry(target, dest, st.st_size, st.st_mtime)]
    else:
        entries = []

    matching_sources = []
    if moved:
        for lib in store.sources():
            try:
                base = Path(lib['root']).resolve()
            except OSError:
                continue
            if source.is_relative_to(base):
                matching_sources.append((len(base.parts), lib, base))
        # Prefer the most specific (deepest) registered source root when sources are nested.
        matching_sources.sort(key=lambda item: item[0], reverse=True)
        matching_sources = matching_sources[:1]

    with db:
        for _, lib, base in matching_sources:
            old = normalize_relative(source.relative_to(base).as_posix())
            old_prefix = old + '/'
            p_start, p_end = _prefix_bounds(old_prefix)
            for table, col in (
                ('videos', 'relative_path'), ('directories', 'relative_path'),
                ('folder_tags', 'path'), ('folder_marks', 'path'),
                ('folder_opens', 'path'), ('folder_like_bonus', 'path'),
            ):
                id_col = 'id' if table == 'videos' else 'rowid'
                rows = db.execute(
                    f'SELECT {id_col},{col} FROM {table} WHERE source_id=? AND '
                    f'({col}=? COLLATE NOCASE OR ({col}>=? COLLATE NOCASE AND {col}<? COLLATE NOCASE))',
                    (lib['id'], old, p_start, p_end),
                ).fetchall()
                for row_id, path in rows:
                    new = dest + path[len(old):]
                    if table == 'videos':
                        db.execute(
                            'DELETE FROM videos WHERE source_id=? AND relative_path=? AND missing=1 AND id!=?',
                            (sid, new, row_id),
                        )
                        for linked in ('thumbnails', 'playback'):
                            db.execute(f'UPDATE {linked} SET relative_path=? WHERE video_id=?', (new, row_id))
                        db.execute(
                            'UPDATE videos SET source_id=?,relative_path=?,name=? WHERE id=?',
                            (sid, new, Path(new).name, row_id),
                        )
                    elif table == 'folder_tags':
                        tag_row = db.execute('SELECT tag FROM folder_tags WHERE rowid=?', (row_id,)).fetchone()
                        if tag_row:
                            db.execute('DELETE FROM folder_tags WHERE rowid=?', (row_id,))
                            db.execute('INSERT OR IGNORE INTO folder_tags VALUES (?,?,?)', (sid, new, tag_row[0]))
                    else:
                        db.execute(f'DELETE FROM {table} WHERE source_id=? AND {col}=? AND rowid!=?', (sid, new, row_id))
                        db.execute(f'UPDATE {table} SET source_id=?,{col}=? WHERE rowid=?', (sid, new, row_id))
        if folders:
            db.executemany(
                'INSERT INTO directories(source_id,relative_path) VALUES (?,?) ON CONFLICT(source_id,relative_path) DO UPDATE SET missing=0',
                [(sid, p) for p in folders],
            )
        for e in entries:
            db.execute(
                """INSERT INTO videos(source_id,relative_path,name,size,modified) VALUES (?,?,?,?,?)
                   ON CONFLICT(source_id,relative_path) DO UPDATE SET name=excluded.name,size=excluded.size,
                   modified=excluded.modified,missing=0""",
                (sid, e.relative_path, Path(e.relative_path).name, e.size, e.modified),
            )
        store.cache_media_info(sid, entries)
    if getattr(store, '_search_index', None) is not None:
        store._search_index.invalidate()


def _existing_catalog_paths(store, sid):
    existing = set()
    for (rel,) in store.db.execute(
        'SELECT relative_path FROM videos WHERE source_id=? UNION SELECT relative_path FROM directories WHERE source_id=?',
        (sid, sid),
    ):
        existing.add(rel.casefold())
        # Include implicit ancestor directories so moving a folder never collides with a video's parent path.
        parts = rel.split('/')[:-1]
        for i in range(1, len(parts) + 1):
            existing.add('/'.join(parts[:i]).casefold())
    return existing


def _shell_transfer(hwnd, cut, source, target):
    import pythoncom
    com_initialized = False
    try:
        pythoncom.CoInitialize()
        com_initialized = True
    except pywintypes.com_error:
        pass
    try:
        return shell.SHFileOperation((
            hwnd,
            shellcon.FO_MOVE if cut else shellcon.FO_COPY,
            str(source),
            str(target),
            shellcon.FOF_ALLOWUNDO | shellcon.FOF_MULTIDESTFILES | (shellcon.FOF_SILENT | shellcon.FOF_NOCONFIRMATION if hwnd == 0 else 0),
            None,
            None,
        ))
    except pywintypes.error as exc:
        raise OSError(f'文件操作失败：{exc.strerror or exc}') from exc
    finally:
        if com_initialized:
            pythoncom.CoUninitialize()


def transfer_paths(store, paths, cut, sid, folder, hwnd=0, on_before_move=None, *, on_item_done=None):
    """Validate and copy/move explicit disk paths into a catalog source directory, updating catalog records."""
    root = Path(store.source(sid)['root']).resolve()
    if folder:
        norm_folder = normalize_relative(folder)
        if has_reparse_component(root, norm_folder):
            raise ValueError('目标文件夹包含符号链接，无法粘贴。')
        directory = (root / norm_folder).resolve()
    else:
        directory = root
    if not directory.is_relative_to(root) or not directory.is_dir():
        raise ValueError('目标文件夹不可用。')
    existing = _existing_catalog_paths(store, sid)
    roots = []
    for s in store.sources():
        try:
            roots.append(Path(s['root']).resolve())
        except OSError:
            pass
    seen = []
    for raw in paths:
        p = Path(raw)
        if is_reparse_point(p):
            raise ValueError(f'不支持直接复制或移动符号链接：{p}')
        source = p.resolve(strict=True)
        if source == source.parent or any(r.is_relative_to(source) for r in roots) or directory.is_relative_to(source):
            raise ValueError(f'不能在此位置粘贴：{p}')
        if any(source.is_relative_to(x) or x.is_relative_to(source) for x in seen):
            raise ValueError('选择中含有重复路径或父子文件夹。')
        seen.append(source)
    if cut and on_before_move:
        on_before_move(seen)
    done = 0
    for source in seen:
        target = directory / source.name
        if cut and source == target:
            continue
        i = 1
        while os.path.lexists(target) or target.relative_to(root).as_posix().casefold() in existing:
            suffix = '' if source.is_dir() else source.suffix
            stem = source.name[:-len(suffix)] if suffix else source.name
            target = directory / f'{stem} - 副本 ({i}){suffix}'
            i += 1
        status, aborted = _shell_transfer(hwnd, cut, source, target)
        if status or aborted or not target.exists() or (cut and source.exists()):
            raise OSError(f'操作未完成：{source}')
        catalog_transfer(store, source, target, sid, root, cut)
        existing.add(target.relative_to(root).as_posix().casefold())
        done += 1
        if on_item_done:
            on_item_done(done)
    return done


def paste_files(store, sid, folder, hwnd, on_before_move=None):
    paths, cut = clipboard_files()
    moved_any = False

    def _mark_done(count):
        nonlocal moved_any
        if count > 0:
            moved_any = True

    try:
        done = transfer_paths(
            store, paths, cut, sid, folder, hwnd=hwnd,
            on_before_move=on_before_move, on_item_done=_mark_done,
        )
    finally:
        if cut and moved_any:
            clear_clipboard()
    return done
