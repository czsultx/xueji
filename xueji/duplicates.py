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


def candidates(db, precision, source_id=None, folder='', *, same_resolution=False):
    if precision not in ('seconds', 'milliseconds'):
        raise ValueError('时长精度只支持 seconds 或 milliseconds。')
    folder_cf = normalize_relative(folder).casefold() if folder else ''
    query = """SELECT s.id,s.root,v.relative_path,v.size,m.duration,m.width,m.height,v.id,v.modified
               FROM videos v JOIN sources s ON s.id=v.source_id
               JOIN media_info m ON m.video_id=v.id AND m.size=v.size AND m.modified=v.modified
               WHERE m.duration>0 AND m.width>0 AND m.height>0 AND v.missing=0"""
    args = ()
    if source_id is not None:
        query += ' AND s.id=?'
        args = (source_id,)
    groups = defaultdict(list)
    for sid, root, relative, size, seconds, width, height, video_id, modified in db.execute(query, args):
        parent = relative.rpartition('/')[0].casefold()
        if source_id is not None and parent != folder_cf:
            continue
        ms = round(seconds * 1000)
        bucket = round(ms / 1000) if precision == 'seconds' else ms
        groups[sid, parent, bucket].append(Candidate(Path(root) / relative, size, width, height, ms, video_id, modified))
    return [
        (key, sorted(rows, key=duplicate_sort_key))
        for key, rows in sorted(groups.items())
        if (len(rows) > 1 if same_resolution else len({(r.width, r.height) for r in rows}) > 1)
    ]
