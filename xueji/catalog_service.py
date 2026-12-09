"""Shared catalog business logic, cover LRU cache, and thread-local SQLite connection pool."""
from collections import OrderedDict
import hashlib
from pathlib import Path
import sqlite3
import threading

from .duplicates import candidates as find_duplicates
from .store import Store


def coerce_recorded_at(raw):
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    s = s.replace(' ', 'T')
    if len(s) == 16 and s[10] == 'T':
        s += ':00'
    return s


def sort_videos(rows, sort='name', sort_desc=False, *, collection_id=None, continue_only=False):
    """Consistent sorting across Desktop WebView2 and Mobile Companion."""
    if collection_id is not None or continue_only:
        return rows
    if sort == 'opens':
        rows.sort(key=lambda r: (r.get('opens', 0), r['name'].casefold()), reverse=not sort_desc)
    elif sort == 'size':
        rows.sort(key=lambda r: (r.get('size', 0), r['name'].casefold()), reverse=not sort_desc)
    elif sort == 'modified':
        rows.sort(key=lambda r: (r.get('modified', 0), r['name'].casefold()), reverse=not sort_desc)
    elif sort == 'duration':
        rows.sort(key=lambda r: (r.get('duration') or 0, r['name'].casefold()), reverse=not sort_desc)
    elif sort == 'milk':
        rows.sort(key=lambda r: (r.get('milk_year', 0), r.get('milk_total', 0), r['name'].casefold()), reverse=not sort_desc)
    else:
        rows.sort(key=lambda r: r['name'].casefold(), reverse=sort_desc)
    if sort == 'name' and not sort_desc:
        rows.sort(key=lambda r: -r.get('favorite', 0))
    return rows


def enrich_videos(store, rows, *, keep_root=False):
    """Attach thumbnail flag, playback progress, and milk counts scoped strictly to `rows`."""
    if not rows:
        return rows
    vid_ids = [r['id'] for r in rows]
    thumb_ids = store.thumbnailed_video_ids(vid_ids)
    pb_map = store.playback_map(vid_ids)
    milk_map = store.milk_counts_map(vid_ids)
    for r in rows:
        vid = r['id']
        r['has_thumb'] = vid in thumb_ids
        yc, tc = milk_map.get(vid, (0, 0))
        r['milk_year'] = yc
        r['milk_total'] = tc
        pb = pb_map.get(vid) or {}
        r['play_position'] = pb.get('position', 0.0)
        r['play_duration'] = pb.get('duration', 0.0)
        r['play_ratio'] = pb.get('ratio', 0.0)
        if not keep_root:
            r.pop('root', None)
    return rows


def scan_duplicates_payload(store, *, precision='seconds', same_resolution=True, scan_all=True,
                            source_id=None, folder='', recursive=False):
    prec = 'milliseconds' if precision in ('ms', 'milliseconds') else 'seconds'
    use_recursive = bool(scan_all or recursive)
    target_sid = None if (scan_all and source_id is None) else source_id
    target_folder = '' if scan_all else (folder or '')
    groups, rel_map = find_duplicates(
        store.db,
        prec,
        source_id=target_sid,
        folder=target_folder,
        same_resolution=bool(same_resolution),
        recursive=use_recursive,
        with_relative=True,
    )
    source_map = {s['id']: s for s in store.sources()}
    thumb_ids = store.thumbnailed_video_ids([r.video_id for _, rows in groups for r in rows])
    result = []
    for (group_sid, _, _), rows in groups:
        src = source_map.get(group_sid)
        root = Path(src['root']) if src else None
        items = []
        for r in rows:
            rel = rel_map.get(r.video_id, '')
            if not rel:
                try:
                    rel = r.path.relative_to(root).as_posix() if root else r.path.name
                except ValueError:
                    rel = store.video(r.video_id)['relative_path']
            items.append({
                'id': r.video_id,
                'name': r.path.name,
                'relative_path': rel,
                'source_name': src['name'] if src else '',
                'width': r.width,
                'height': r.height,
                'size': r.size,
                'ms': r.ms,
                'has_thumb': r.video_id in thumb_ids,
                'stamp': [group_sid, rel, r.size, r.modified],
            })
        result.append(items)
    missing_media = store.missing_media_info_count(
        source_id=None if scan_all else source_id,
        folder='' if scan_all else (folder or ''),
    )
    return {'groups': result, 'missing_media_count': missing_media}


def build_milk_stats_payload(store, *, year=None, month=None, date=None, video_id=None,
                             snapshot_key=None, query='', sort='count',
                             include_daily=False, include_counts=True):
    """Build milk analytics payload without duplicating milk_video_stats()."""
    videos = store.milk_video_stats(year=year, month=month, query=query, sort=sort)
    if month is None and not query.strip() and sort == 'count':
        top_video = videos[0] if videos else None
        summary = store.milk_summary(year=year, include_top=False)
        summary['top_video'] = top_video
    else:
        summary = store.milk_summary(year=year, include_top=True)
    payload = {
        'years': store.milk_years(),
        'summary': summary,
        'timeline': store.milk_timeline(
            year=year, month=month, date=date,
            video_id=video_id, snapshot_key=snapshot_key, query=query,
        ),
        'videos': videos,
    }
    if include_daily:
        payload['daily'] = store.milk_daily_map(year)
    if include_counts:
        payload['counts'] = store.counts()
    return payload


class StorePool:
    """Thread-local SQLite Store & read-only cover connection cache with clean invalidation on restore/shutdown."""

    def __init__(self, db_path, *, cover_cache_size=256):
        self.db_path = Path(db_path).absolute()
        self._local = threading.local()
        self._lock = threading.Lock()
        self._generation = 0
        self._all_stores = set()
        self._all_ro = set()
        self._cover_lock = threading.Lock()
        self._cover_cache = OrderedDict()
        self._cover_cache_size = max(16, int(cover_cache_size))
        self._cover_data_version = None

    def get_store(self):
        gen = self._generation
        entry = getattr(self._local, 'store_entry', None)
        if entry is not None and entry[0] == gen:
            return entry[1]
        if entry is not None:
            self._close_single_store(entry[1])
            self._local.store_entry = None
        store = Store(self.db_path, initialize_schema=False, check_same_thread=False)
        with self._lock:
            if self._generation != gen:
                store.close(checkpoint=False)
                return self.get_store()
            self._all_stores.add(store)
        self._local.store_entry = (gen, store)
        return store

    def _get_ro_conn(self):
        gen = self._generation
        entry = getattr(self._local, 'ro_entry', None)
        if entry is not None and entry[0] == gen:
            return entry[1]
        if entry is not None:
            self._close_single_ro(entry[1])
            self._local.ro_entry = None
        conn = sqlite3.connect(self.db_path.as_uri() + '?mode=ro', uri=True, check_same_thread=False)
        conn.execute('PRAGMA busy_timeout=5000')
        conn.execute('PRAGMA cache_size=-8192')
        with self._lock:
            if self._generation != gen:
                conn.close()
                return self._get_ro_conn()
            self._all_ro.add(conn)
        self._local.ro_entry = (gen, conn)
        return conn

    def get_cover(self, video_id):
        """Return (etag, png_bytes) or None, backed by an in-memory LRU auto-invalidated via PRAGMA data_version."""
        vid = int(video_id)
        conn = self._get_ro_conn()
        data_ver = conn.execute('PRAGMA data_version').fetchone()[0]
        with self._cover_lock:
            if self._cover_data_version != data_ver:
                self._cover_cache.clear()
                self._cover_data_version = data_ver
            cached = self._cover_cache.get(vid)
            if cached is not None:
                self._cover_cache.move_to_end(vid)
                return cached
        row = conn.execute(
            '''SELECT t.image FROM thumbnails t JOIN videos v ON v.id=t.video_id
               WHERE v.id=? AND t.size=v.size AND t.modified=v.modified
               AND t.relative_path=v.relative_path COLLATE NOCASE''',
            (vid,),
        ).fetchone()
        if not row:
            return None
        img = row[0]
        etag = '"' + hashlib.sha256(img).hexdigest()[:16] + '"'
        item = (etag, img)
        with self._cover_lock:
            if self._cover_data_version == data_ver:
                self._cover_cache[vid] = item
                self._cover_cache.move_to_end(vid)
                while len(self._cover_cache) > self._cover_cache_size:
                    self._cover_cache.popitem(last=False)
        return item

    def invalidate_covers(self):
        with self._cover_lock:
            self._cover_cache.clear()
            self._cover_data_version = None

    def _close_single_store(self, store):
        with self._lock:
            self._all_stores.discard(store)
        try:
            store.close(checkpoint=False)
        except Exception:
            pass

    def _close_single_ro(self, conn):
        with self._lock:
            self._all_ro.discard(conn)
        try:
            conn.close()
        except Exception:
            pass

    def close_all(self):
        with self._lock:
            self._generation += 1
            stores = list(self._all_stores)
            ros = list(self._all_ro)
            self._all_stores.clear()
            self._all_ro.clear()
        self.invalidate_covers()
        for store in stores:
            try:
                store.close(checkpoint=False)
            except Exception:
                pass
        for conn in ros:
            try:
                conn.close()
            except Exception:
                pass
