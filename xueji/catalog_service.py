"""Shared catalog business logic, bounded HTTP worker pool, cover LRU cache, and bounded SQLite pool."""
from collections import OrderedDict
from contextlib import contextmanager
import hashlib
from http.server import HTTPServer
from pathlib import Path
import queue
from socketserver import ThreadingMixIn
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


class _DaemonWorkerPool:
    """Bounded daemon thread pool so HTTP servers reuse workers without blocking process exit."""

    def __init__(self, max_workers=32, max_queue=128):
        self._max_workers = max(1, int(max_workers))
        self._q = queue.Queue(maxsize=max(1, int(max_queue)))
        self._lock = threading.Lock()
        self._workers = 0
        self._busy = 0
        self._closed = False

    def submit(self, fn, *args):
        with self._lock:
            if self._closed:
                return False
            try:
                self._q.put_nowait((fn, args))
            except queue.Full:
                return False
            needed = self._busy + self._q.qsize()
            if needed > self._workers and self._workers < self._max_workers:
                self._workers += 1
                threading.Thread(target=self._run, daemon=True).start()
            return True

    def _run(self):
        while True:
            try:
                item = self._q.get(timeout=30.0)
            except queue.Empty:
                with self._lock:
                    if self._q.empty() or self._closed:
                        self._workers = max(0, self._workers - 1)
                        return
                continue
            if item is None:
                with self._lock:
                    self._workers = max(0, self._workers - 1)
                return
            fn, args = item
            with self._lock:
                self._busy += 1
            try:
                fn(*args)
            finally:
                with self._lock:
                    self._busy = max(0, self._busy - 1)

    def shutdown(self, on_drop=None):
        with self._lock:
            self._closed = True
            dropped = []
            while True:
                try:
                    item = self._q.get_nowait()
                except queue.Empty:
                    break
                if item is not None:
                    dropped.append(item)
            for _ in range(self._workers):
                try:
                    self._q.put_nowait(None)
                except queue.Full:
                    break
        if on_drop is not None:
            for fn, args in dropped:
                on_drop(fn, args)


class PooledHTTPServer(ThreadingMixIn, HTTPServer):
    """HTTP server backed by a bounded daemon worker pool (replaces unbounded thread-per-connection)."""
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 64
    max_workers = 32
    max_queued_requests = 128

    def __init__(self, server_address, RequestHandlerClass, bind_and_activate=True):
        self._worker_pool = _DaemonWorkerPool(max_workers=self.max_workers, max_queue=self.max_queued_requests)
        super().__init__(server_address, RequestHandlerClass, bind_and_activate=bind_and_activate)

    def process_request(self, request, client_address):
        if not self._worker_pool.submit(self.process_request_thread, request, client_address):
            self.shutdown_request(request)

    def server_close(self):
        try:
            super().server_close()
        finally:
            pool = getattr(self, '_worker_pool', None)
            if pool is not None:
                pool.shutdown(on_drop=lambda _fn, args: self.shutdown_request(args[0]) if args else None)


class StorePool:
    """Bounded SQLite Store & read-only connection pool with explicit cover_epoch cache invalidation."""

    def __init__(self, db_path, *, cover_cache_size=256, max_conns=8):
        self.db_path = Path(db_path).absolute()
        self._lock = threading.Lock()
        self._generation = 0
        self._max_conns = max(1, int(max_conns))
        self._store_idle = queue.LifoQueue(maxsize=self._max_conns)
        self._ro_idle = queue.LifoQueue(maxsize=self._max_conns)
        self._live_stores = set()
        self._live_ro = set()
        self._cover_lock = threading.Lock()
        self._cover_cache = OrderedDict()
        self._cover_cache_size = max(16, int(cover_cache_size))
        self._cover_epoch = 0

    def _new_store(self, gen):
        store = Store(self.db_path, initialize_schema=False, check_same_thread=False)
        with self._lock:
            if self._generation != gen:
                store.close(checkpoint=False)
                return None
            self._live_stores.add(store)
        return store

    def _new_ro(self, gen):
        conn = sqlite3.connect(self.db_path.as_uri() + '?mode=ro', uri=True, check_same_thread=False)
        conn.execute('PRAGMA busy_timeout=5000')
        conn.execute('PRAGMA cache_size=-8192')
        with self._lock:
            if self._generation != gen:
                conn.close()
                return None
            self._live_ro.add(conn)
        return conn

    @contextmanager
    def borrow_store(self):
        store = None
        gen = self._generation
        while store is None:
            try:
                entry_gen, candidate = self._store_idle.get_nowait()
            except queue.Empty:
                gen = self._generation
                store = self._new_store(gen)
                continue
            if entry_gen == gen:
                store = candidate
            else:
                self._retire_store(candidate)
        try:
            yield store
        finally:
            try:
                if store.db.in_transaction:
                    store.db.rollback()
            except sqlite3.Error:
                pass
            returned = False
            with self._lock:
                if self._generation == gen:
                    try:
                        self._store_idle.put_nowait((gen, store))
                        returned = True
                    except queue.Full:
                        pass
            if not returned:
                self._retire_store(store)

    @contextmanager
    def borrow_ro(self):
        conn = None
        gen = self._generation
        while conn is None:
            try:
                entry_gen, candidate = self._ro_idle.get_nowait()
            except queue.Empty:
                gen = self._generation
                conn = self._new_ro(gen)
                continue
            if entry_gen == gen:
                conn = candidate
            else:
                self._retire_ro(candidate)
        try:
            yield conn
        finally:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            returned = False
            with self._lock:
                if self._generation == gen:
                    try:
                        self._ro_idle.put_nowait((gen, conn))
                        returned = True
                    except queue.Full:
                        pass
            if not returned:
                self._retire_ro(conn)

    def get_cover(self, video_id):
        """Return (etag, image_bytes) or None, backed by an in-memory LRU invalidated explicitly via cover_epoch."""
        vid = int(video_id)
        with self._cover_lock:
            epoch = self._cover_epoch
            cached = self._cover_cache.get(vid)
            if cached is not None:
                self._cover_cache.move_to_end(vid)
                return cached
        with self.borrow_ro() as conn:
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
            if self._cover_epoch == epoch:
                self._cover_cache[vid] = item
                self._cover_cache.move_to_end(vid)
                while len(self._cover_cache) > self._cover_cache_size:
                    self._cover_cache.popitem(last=False)
        return item

    def invalidate_covers(self, video_id=None):
        with self._cover_lock:
            if video_id is not None:
                self._cover_cache.pop(int(video_id), None)
            else:
                self._cover_epoch += 1
                self._cover_cache.clear()

    def _retire_store(self, store):
        with self._lock:
            self._live_stores.discard(store)
        try:
            store.close(checkpoint=False)
        except Exception:
            pass

    def _retire_ro(self, conn):
        with self._lock:
            self._live_ro.discard(conn)
        try:
            conn.close()
        except Exception:
            pass

    def close_all(self):
        with self._lock:
            self._generation += 1
            while True:
                try:
                    self._store_idle.get_nowait()
                except queue.Empty:
                    break
            while True:
                try:
                    self._ro_idle.get_nowait()
                except queue.Empty:
                    break
            stores = list(self._live_stores)
            ros = list(self._live_ro)
            self._live_stores.clear()
            self._live_ro.clear()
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
