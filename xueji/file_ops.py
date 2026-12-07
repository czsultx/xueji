"""Windows Explorer file clipboard and catalog updates for explicit paste actions."""
import struct
from pathlib import Path
import win32clipboard as cb
from win32com.shell import shell, shellcon
from .scanner import VIDEO_EXTENSIONS, scan, media_entry

EFFECT = cb.RegisterClipboardFormat('Preferred DropEffect')


def copy_paths(paths, cut=False):
    paths = [Path(p) for p in paths]
    if not paths or any(not p.exists() for p in paths):
        raise ValueError('文件不可用，请接入资料盘并确认路径。')
    data = struct.pack('<IiiII',20,0,0,0,1) + ('\0'.join(map(str,paths))+'\0\0').encode('utf-16le')
    cb.OpenClipboard()
    try:
        cb.EmptyClipboard()
        cb.SetClipboardData(cb.CF_HDROP,data)
        cb.SetClipboardData(EFFECT,struct.pack('<I',2 if cut else 1))
    finally:
        cb.CloseClipboard()


def clipboard_files():
    cb.OpenClipboard()
    try:
        if not cb.IsClipboardFormatAvailable(cb.CF_HDROP):
            raise ValueError('剪贴板中没有文件。')
        paths = [Path(p) for p in cb.GetClipboardData(cb.CF_HDROP)]
        cut = cb.IsClipboardFormatAvailable(EFFECT) and int.from_bytes(cb.GetClipboardData(EFFECT)[:4],'little')==2
        return paths,cut
    finally:
        cb.CloseClipboard()


def catalog_transfer(store, source, target, sid, root, moved):
    source = Path(source).resolve()
    target = Path(target).resolve()
    root = Path(root).resolve()
    dest = target.relative_to(root).as_posix()
    db = store.db
    with db:
        if moved:
            for lib in store.sources():
                base = Path(lib['root']).resolve()
                if not source.is_relative_to(base):
                    continue
                old = source.relative_to(base).as_posix()
                for table, col in [('videos', 'relative_path'), ('directories', 'relative_path'),
                                   ('folder_tags', 'path'), ('folder_marks', 'path'), ('folder_opens', 'path'), ('folder_like_bonus', 'path')]:
                    id_col = 'id' if table == 'videos' else 'rowid'
                    # Bound paths are literal, including names containing SQL wildcards.
                    rows = db.execute(f'SELECT {id_col},{col} FROM {table} WHERE source_id=? AND '
                                      f'({col}=? OR substr({col},1,?)=? COLLATE NOCASE)',
                                      (lib['id'], old, len(old)+1, old+'/')).fetchall()
                    for row_id, path in rows:
                        new = dest + path[len(old):]
                        if table == 'videos':
                            db.execute('DELETE FROM videos WHERE source_id=? AND relative_path=? AND missing=1 AND id!=?',
                                       (sid, new, row_id))
                            for linked in ('thumbnails', 'playback'):
                                db.execute(f'UPDATE {linked} SET relative_path=? WHERE video_id=?', (new, row_id))
                            db.execute('UPDATE videos SET source_id=?,relative_path=?,name=? WHERE id=?',
                                       (sid, new, Path(new).name, row_id))
                        elif table == 'folder_tags':
                            tag_row = db.execute('SELECT tag FROM folder_tags WHERE rowid=?', (row_id,)).fetchone()
                            if tag_row:
                                db.execute('DELETE FROM folder_tags WHERE rowid=?', (row_id,))
                                db.execute('INSERT OR IGNORE INTO folder_tags VALUES (?,?,?)', (sid, new, tag_row[0]))
                        else:
                            db.execute(f'DELETE FROM {table} WHERE source_id=? AND {col}=? AND rowid!=?', (sid, new, row_id))
                            db.execute(f'UPDATE {table} SET source_id=?,{col}=? WHERE rowid=?', (sid, new, row_id))
                break
        if target.is_dir():
            snapshot = scan(target, cached_media=store.media_cache(sid))
            folders = [dest] + [dest + '/' + p for p in snapshot.folders]
            db.executemany('INSERT INTO directories(source_id,relative_path) VALUES (?,?) ON CONFLICT(source_id,relative_path) DO UPDATE SET missing=0', [(sid, p) for p in folders])
            from dataclasses import replace
            entries = [replace(e, relative_path=dest + '/' + e.relative_path) for e in snapshot]
        elif target.suffix.lower() in VIDEO_EXTENSIONS:
            st = target.stat()
            cached = store.media_cache(sid).get((dest.casefold(), st.st_size, st.st_mtime))
            if cached is not None:
                from .scanner import ScanEntry
                entries = [ScanEntry(dest, st.st_size, st.st_mtime, *cached)]
            else:
                entries = [media_entry(target, dest, st.st_size, st.st_mtime)]
        else:
            entries = []
        for e in entries:
            db.execute("""INSERT INTO videos(source_id,relative_path,name,size,modified) VALUES (?,?,?,?,?)
                       ON CONFLICT(source_id,relative_path) DO UPDATE SET name=excluded.name,size=excluded.size,
                       modified=excluded.modified,missing=0""", (sid, e.relative_path, Path(e.relative_path).name, e.size, e.modified))
        store.cache_media_info(sid, entries)


def paste_files(store,sid,folder,hwnd,on_before_move=None):
    paths,cut=clipboard_files()
    root=Path(store.source(sid)['root']).resolve()
    directory=(root/folder).resolve()
    if not directory.is_relative_to(root) or not directory.is_dir():
        raise ValueError('目标文件夹不可用。')
    existing={r[0].casefold() for r in store.db.execute(
        'SELECT relative_path FROM videos WHERE source_id=? UNION SELECT relative_path FROM directories WHERE source_id=?',(sid,sid))}
    roots={Path(s['root']).resolve() for s in store.sources()}
    seen=[]
    for p in paths:
        source=p.resolve(strict=True)
        if p!=source or source==source.parent or any(r.is_relative_to(source) for r in roots) or directory.is_relative_to(source):
            raise ValueError(f'不能在此位置粘贴：{p}')
        if any(source.is_relative_to(x) or x.is_relative_to(source) for x in seen):
            raise ValueError('选择中含有重复路径或父子文件夹。')
        seen.append(source)
    if cut and on_before_move:
        on_before_move(seen)
    done=0
    for source in seen:
        target=directory/source.name
        if cut and source==target:
            continue
        i=1
        while target.exists() or target.relative_to(root).as_posix().casefold() in existing:
            suffix='' if source.is_dir() else source.suffix
            stem=source.name[:-len(suffix)] if suffix else source.name
            target=directory/f'{stem} - 副本 ({i}){suffix}'
            i+=1
        status,aborted=shell.SHFileOperation((hwnd,shellcon.FO_MOVE if cut else shellcon.FO_COPY,
            str(source),str(target),shellcon.FOF_ALLOWUNDO|shellcon.FOF_MULTIDESTFILES,None,None))
        if status or aborted or not target.exists() or (cut and source.exists()):
            raise OSError(f'操作未完成：{source}')
        catalog_transfer(store,source,target,sid,root,cut)
        existing.add(target.relative_to(root).as_posix().casefold())
        done+=1
    return done
