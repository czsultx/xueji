"""Read-only duplicate candidates from cached catalog metadata."""
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple


class Candidate(NamedTuple):
    path: Path
    size: int
    width: int
    height: int
    ms: int
    video_id: int
    modified: float



def duration_text(ms):
    seconds, fraction = divmod(ms, 1000)
    return f'{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}.{fraction:03}'


def candidates(db, precision, source_id=None, folder='', *, same_resolution=False):
    query = """SELECT s.id,s.root,v.relative_path,v.size,m.duration,m.width,m.height,v.id,v.modified
               FROM videos v JOIN sources s ON s.id=v.source_id
               JOIN media_info m ON m.video_id=v.id AND m.size=v.size AND m.modified=v.modified
               WHERE m.duration>0 AND m.width>0 AND m.height>0 AND v.missing=0"""
    args = ()
    if source_id is not None:
        query += ' AND s.id=?'
        args = (source_id,)
    groups = defaultdict(list)
    for sid, root, relative, size, seconds, width, height, video_id, modified in db.execute(query,args):
        parent = relative.rpartition('/')[0].casefold()
        if source_id is not None and parent != folder.casefold():
            continue
        ms = round(seconds*1000)
        bucket = int(seconds) if precision == 'seconds' else ms
        groups[sid,parent,bucket].append(Candidate(Path(root)/relative,size,width,height,ms,video_id,modified))
    return [(key, sorted(rows,key=lambda r:(-r[2]*r[3],-r[1],r[0].name.casefold())))
            for key,rows in sorted(groups.items())
            if (len(rows) > 1 if same_resolution else len({(r[2],r[3]) for r in rows}) > 1)]
