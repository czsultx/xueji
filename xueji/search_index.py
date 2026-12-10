"""Derived SQLite FTS5 (trigram) sidecar search index; keeps catalog Schema v11 untouched and disks read-only."""
import os
from pathlib import Path
import sqlite3
import threading


class SearchIndex:
    """Lazily materialized trigram FTS5 sidecar (<db_stem>.search.sqlite3) for sub-10ms substring search."""

    MIN_VIDEOS = 500

    def __init__(self, main_db_path, *, guard=None, min_videos=None):
        self.main_db_path = Path(main_db_path).absolute()
        self.index_path = self.main_db_path.parent / f'{self.main_db_path.stem}.search.sqlite3'
        self._guard = guard
        self.min_videos = self.MIN_VIDEOS if min_videos is None else int(min_videos)
        self._lock = threading.Lock()
        self._conn = None
        self._dirty = False
        self._last_main_data_ver = None

    def _allowed(self):
        if self._guard is None:
            return True
        try:
            return not self._guard(self.index_path)
        except Exception:
            return False

    def _open_rw(self, *, create=False):
        if not self._allowed():
            return None
        if create:
            conn = sqlite3.connect(str(self.index_path), check_same_thread=False)
        else:
            if not os.path.exists(self.index_path):
                return None
            conn = sqlite3.connect(self.index_path.as_uri() + '?mode=rw', uri=True, check_same_thread=False)
        conn.execute('PRAGMA busy_timeout=5000')
        conn.execute('PRAGMA temp_store=MEMORY')
        try:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('PRAGMA synchronous=NORMAL')
        except sqlite3.OperationalError:
            pass
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE VIRTUAL TABLE IF NOT EXISTS video_fts USING fts5(
                name, relative_path, notes, tags, tokenize='trigram'
            );
            """
        )
        return conn

    def _ensure_conn(self, *, create=False):
        if self._conn is not None:
            return self._conn
        try:
            conn = self._open_rw(create=create)
        except sqlite3.Error:
            return None
        if conn is not None:
            self._conn = conn
        return self._conn

    @staticmethod
    def _main_signature(main_db):
        row = main_db.execute(
            '''SELECT COUNT(*), COALESCE(MAX(id), 0),
                      COALESCE(SUM(length(name) + length(relative_path) + length(notes)), 0),
                      (SELECT COUNT(*) FROM tags),
                      (SELECT COALESCE(SUM(length(tag)), 0) FROM tags)
               FROM videos'''
        ).fetchone()
        return f'{row[0]}:{row[1]}:{row[2]}:{row[3]}:{row[4]}', int(row[0])

    def _rebuild_unlocked(self, main_db, conn, sig):
        tags_by_vid = {}
        for vid, tag in main_db.execute('SELECT video_id, tag FROM tags ORDER BY video_id, rowid'):
            tags_by_vid.setdefault(vid, []).append(tag)
        rows = [
            (vid, name, rel, notes, '\n'.join(tags_by_vid.get(vid, ())))
            for vid, name, rel, notes in main_db.execute(
                'SELECT id, name, relative_path, notes FROM videos'
            )
        ]
        with conn:
            conn.execute('DELETE FROM video_fts')
            if rows:
                conn.executemany(
                    'INSERT INTO video_fts(rowid, name, relative_path, notes, tags) VALUES (?,?,?,?,?)',
                    rows,
                )
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('sig', ?)", (sig,))

    def _ensure_synced_unlocked(self, main_db):
        data_ver = main_db.execute('PRAGMA data_version').fetchone()[0]
        if self._conn is not None and not self._dirty and self._last_main_data_ver == data_ver:
            return self._conn

        total_row = main_db.execute('SELECT COUNT(*) FROM videos').fetchone()
        if not total_row or int(total_row[0]) < self.min_videos:
            return None

        conn = self._ensure_conn(create=True)
        if conn is None:
            return None

        sig, _ = self._main_signature(main_db)
        row = conn.execute("SELECT value FROM meta WHERE key='sig'").fetchone()
        if row is None or row[0] != sig:
            self._rebuild_unlocked(main_db, conn, sig)
        self._dirty = False
        self._last_main_data_ver = data_ver
        return conn

    def query_ids(self, main_db, query_text):
        """Return matching video IDs for len >= 3 substring query, or None to fall back to LIKE."""
        q = str(query_text or '').strip()
        if len(q) < 3:
            return None
        expr = '"' + q.replace('"', '""') + '"'
        with self._lock:
            try:
                conn = self._ensure_synced_unlocked(main_db)
                if conn is None:
                    return None
                return [r[0] for r in conn.execute('SELECT rowid FROM video_fts WHERE video_fts MATCH ?', (expr,))]
            except sqlite3.Error:
                return None

    def upsert_videos(self, main_db, video_ids):
        """Incrementally update FTS rows if the sidecar already exists; never creates one for small catalogs."""
        ids = list(dict.fromkeys(int(x) for x in (video_ids or ())))
        if not ids:
            return
        with self._lock:
            self._dirty = True
            conn = self._ensure_conn(create=False)
            if conn is None:
                return
            try:
                marks = ','.join('?' for _ in ids)
                tags_by_vid = {}
                for vid, tag in main_db.execute(
                    f'SELECT video_id, tag FROM tags WHERE video_id IN ({marks}) ORDER BY rowid', ids
                ):
                    tags_by_vid.setdefault(vid, []).append(tag)
                rows = [
                    (vid, name, rel, notes, '\n'.join(tags_by_vid.get(vid, ())))
                    for vid, name, rel, notes in main_db.execute(
                        f'SELECT id, name, relative_path, notes FROM videos WHERE id IN ({marks})', ids
                    )
                ]
                sig, _ = self._main_signature(main_db)
                with conn:
                    conn.executemany('DELETE FROM video_fts WHERE rowid=?', [(vid,) for vid in ids])
                    if rows:
                        conn.executemany(
                            'INSERT INTO video_fts(rowid, name, relative_path, notes, tags) VALUES (?,?,?,?,?)',
                            rows,
                        )
                    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('sig', ?)", (sig,))
                self._dirty = False
                self._last_main_data_ver = main_db.execute('PRAGMA data_version').fetchone()[0]
            except sqlite3.Error:
                self._dirty = True

    def delete_videos(self, main_db, video_ids):
        ids = list(dict.fromkeys(int(x) for x in (video_ids or ())))
        if not ids:
            return
        with self._lock:
            self._dirty = True
            conn = self._ensure_conn(create=False)
            if conn is None:
                return
            try:
                sig, _ = self._main_signature(main_db)
                with conn:
                    conn.executemany('DELETE FROM video_fts WHERE rowid=?', [(vid,) for vid in ids])
                    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('sig', ?)", (sig,))
                self._dirty = False
                self._last_main_data_ver = main_db.execute('PRAGMA data_version').fetchone()[0]
            except sqlite3.Error:
                self._dirty = True

    def invalidate(self):
        """Mark any existing sidecar stale so the next search rebuilds from main_db."""
        with self._lock:
            self._dirty = True
            self._last_main_data_ver = None
            conn = self._ensure_conn(create=False)
            if conn is None:
                return
            try:
                with conn:
                    conn.execute("DELETE FROM meta WHERE key='sig'")
            except sqlite3.Error:
                pass

    def close(self):
        with self._lock:
            conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
