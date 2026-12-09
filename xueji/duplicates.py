"""Read-only duplicate candidates from cached catalog metadata."""
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

from .formatting import duration_text, duplicate_sort_key
from .paths import normalize_relative


class Candidate(NamedTuple):
    path: Path
    size: int
    width: int
    height: int
    ms: int
    video_id: int
    modified: float


def candidates(db, precision, source_id=None, folder='', *, same_resolution=False, recursive=False, with_relative=False):
    if precision not in ('seconds', 'milliseconds'):
        raise ValueError('时长精度只支持 seconds 或 milliseconds。')
    folder_norm = normalize_relative(folder) if folder else ''
    folder_cf = folder_norm.casefold()
    query = """SELECT s.id,s.root,v.relative_path,v.size,m.duration,m.width,m.height,v.id,v.modified
               FROM videos v JOIN sources s ON s.id=v.source_id
               JOIN media_info m ON m.video_id=v.id AND m.size=v.size AND m.modified=v.modified
               WHERE m.duration>0 AND m.width>0 AND m.height>0 AND v.missing=0"""
    args = []
    if source_id is not None:
        query += ' AND s.id=?'
        args.append(source_id)
        if folder_norm:
            query += ' AND v.relative_path>=? COLLATE NOCASE AND v.relative_path<? COLLATE NOCASE'
            args.extend([folder_norm + '/', folder_norm + '0'])
    groups = defaultdict(list)
    rel_map = {}
    for sid, root, relative, size, seconds, width, height, video_id, modified in db.execute(query, args):
        parent = relative.rpartition('/')[0].casefold()
        if source_id is not None and not recursive and parent != folder_cf:
            continue
        ms = round(seconds * 1000)
        bucket = round(ms / 1000) if precision == 'seconds' else ms
        groups[sid, parent, bucket].append(
            Candidate(Path(root) / relative, size, width, height, ms, video_id, modified)
        )
        if with_relative:
            rel_map[video_id] = relative
    result = [
        (key, sorted(rows, key=duplicate_sort_key))
        for key, rows in sorted(groups.items())
        if (len(rows) > 1 if same_resolution else len({(r.width, r.height) for r in rows}) > 1)
    ]
    return (result, rel_map) if with_relative else result
