"""SQLite catalog. All browsing is independent of source disk availability."""
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3

from .backup import BackupMixin
from .paths import normalize_relative, normalize_root
from .search_index import SearchIndex
from .thumbnails import validate_thumbnail
from .video_config import VideoConfigs

STATES = ('未学', '在学', '已学')
MAX_LIKE_COUNT = 2**63 - 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, root TEXT NOT NULL,
 last_scan TEXT);
CREATE TABLE IF NOT EXISTS videos (
 id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 relative_path TEXT NOT NULL COLLATE NOCASE, name TEXT NOT NULL,
 size INTEGER NOT NULL DEFAULT 0, modified REAL NOT NULL DEFAULT 0,
 missing INTEGER NOT NULL DEFAULT 0 CHECK(missing IN (0,1)),
 notes TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT '未学'
 CHECK(state IN ('未学','在学','已学')),
 UNIQUE(source_id, relative_path));
CREATE TABLE IF NOT EXISTS tags (
 video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
 tag TEXT NOT NULL COLLATE NOCASE, PRIMARY KEY(video_id,tag));
CREATE TABLE IF NOT EXISTS collections (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS collection_items (
 collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
 video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
 position INTEGER NOT NULL, PRIMARY KEY(collection_id,video_id));
CREATE TABLE IF NOT EXISTS favorites (
 video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS directories (
 source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 relative_path TEXT NOT NULL COLLATE NOCASE,
 missing INTEGER NOT NULL DEFAULT 0 CHECK(missing IN (0,1)),
 PRIMARY KEY(source_id, relative_path));
CREATE TABLE IF NOT EXISTS thumbnails (
 video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
 image BLOB NOT NULL, size INTEGER NOT NULL, modified REAL NOT NULL,
 relative_path TEXT NOT NULL COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS playback (
 video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
 position REAL NOT NULL, duration REAL NOT NULL,
 size INTEGER NOT NULL, modified REAL NOT NULL, relative_path TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS video_configs (
 video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
 config_id TEXT NOT NULL UNIQUE, document TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS folder_marks (
 source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 path TEXT NOT NULL COLLATE NOCASE, favorite INTEGER NOT NULL DEFAULT 0 CHECK(favorite IN (0,1)),
 pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1)), PRIMARY KEY(source_id,path));
CREATE TABLE IF NOT EXISTS folder_tags (
 source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 path TEXT NOT NULL COLLATE NOCASE, tag TEXT NOT NULL COLLATE NOCASE, PRIMARY KEY(source_id,path,tag));
CREATE TABLE IF NOT EXISTS video_opens (
 video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
 opens INTEGER NOT NULL CHECK(opens>=0));
CREATE TABLE IF NOT EXISTS folder_opens (
 source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 path TEXT NOT NULL COLLATE NOCASE, opens INTEGER NOT NULL CHECK(opens>=0),
 PRIMARY KEY(source_id,path));
CREATE TABLE IF NOT EXISTS media_info (
 video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
 size INTEGER NOT NULL, modified REAL NOT NULL, duration REAL NOT NULL CHECK(duration>=0),
 width INTEGER NOT NULL CHECK(width>=0), height INTEGER NOT NULL CHECK(height>=0));
CREATE TABLE IF NOT EXISTS video_like_bonus (
 video_id INTEGER PRIMARY KEY REFERENCES favorites(video_id) ON DELETE CASCADE,
 extra INTEGER NOT NULL CHECK(extra>0));
CREATE TABLE IF NOT EXISTS folder_like_bonus (
 source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE, path TEXT NOT NULL COLLATE NOCASE,
 extra INTEGER NOT NULL CHECK(extra>0), PRIMARY KEY(source_id,path));
CREATE TABLE IF NOT EXISTS milk_logs (
 id INTEGER PRIMARY KEY,
 video_id INTEGER REFERENCES videos(id) ON DELETE SET NULL,
 video_name TEXT NOT NULL,
 source_name TEXT NOT NULL DEFAULT '',
 relative_path TEXT NOT NULL DEFAULT '',
 recorded_at TEXT NOT NULL,
 position REAL NOT NULL DEFAULT 0 CHECK(position>=0),
 note TEXT NOT NULL DEFAULT '');
DROP INDEX IF EXISTS idx_video_source;
CREATE INDEX IF NOT EXISTS idx_tag ON tags(tag);
CREATE INDEX IF NOT EXISTS idx_collection_items_video ON collection_items(video_id);
CREATE INDEX IF NOT EXISTS idx_videos_name ON videos(name COLLATE NOCASE, id);
CREATE INDEX IF NOT EXISTS idx_videos_state ON videos(state, name COLLATE NOCASE, id);
CREATE INDEX IF NOT EXISTS idx_thumbnails_meta ON thumbnails(video_id, size, modified, relative_path);
CREATE INDEX IF NOT EXISTS idx_milk_recorded ON milk_logs(recorded_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_milk_video ON milk_logs(video_id, recorded_at DESC);
PRAGMA user_version=11;
"""
TABLES = (
    'sources', 'videos', 'tags', 'collections', 'collection_items', 'favorites',
    'directories', 'thumbnails', 'playback', 'video_configs', 'folder_marks',
    'folder_tags', 'video_opens', 'folder_opens', 'media_info',
    'video_like_bonus', 'folder_like_bonus', 'milk_logs',
)
VERSION_TABLES = {
    1: TABLES[:5], 2: TABLES[:6], 3: TABLES[:7], 4: TABLES[:8],
    5: TABLES[:9], 6: TABLES[:10], 7: TABLES[:12], 8: TABLES[:14],
    9: TABLES[:15], 10: TABLES[:17], 11: TABLES,
}
SCHEMA_VERSION = 11
MAX_MILK_NOTE_LEN = 500


def clean_tags(tags):
    if isinstance(tags, (str, bytes)):
        raise ValueError('标签列表格式无效。')
    found = {}
    for tag in tags:
        tag = str(tag).strip()
        if tag:
            if len(tag) > 80:
                raise ValueError('每个标签最多 80 个字符。')
            found.setdefault(tag.casefold(), tag)
    return list(found.values())


def required_name(name):
    name = str(name).strip()
    if not name:
        raise ValueError('名称不能为空。')
    return name


def normalize_recorded_at(value=None):
    if value is None:
        return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
    if not isinstance(value, str) or len(value) != 19:
        raise ValueError('记录时间格式无效，应为 YYYY-MM-DDTHH:MM:SS。')
    try:
        datetime.strptime(value, '%Y-%m-%dT%H:%M:%S')
    except ValueError as exc:
        raise ValueError('记录时间无效。') from exc
    return value


def _folder_bounds(folder_norm):
    """Half-open [start, end) bounds for paths under folder_norm under ASCII COLLATE NOCASE."""
    return folder_norm + '/', folder_norm + '0'


def _year_bounds(year):
    y = int(year)
    return f'{y:04d}-01-01T00:00:00', f'{y + 1:04d}-01-01T00:00:00'


def _month_bounds(year, month):
    y, m = int(year), int(month)
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return f'{y:04d}-{m:02d}-01T00:00:00', f'{ny:04d}-{nm:02d}-01T00:00:00'


def _day_bounds(day_str):
    d = str(day_str)[:10]
    return f'{d}T00:00:00', f'{d}T23:59:59'


def _strip_prefix_parts(path, prefix_cf):
    """Unicode-safe prefix stripping by path components (immune to casefold length changes)."""
    parts = path.split('/')
    n = len(prefix_cf)
    if n == 0:
        return parts
    if len(parts) <= n:
        return None
    if [p.casefold() for p in parts[:n]] != prefix_cf:
        return None
    return parts[n:]


class Store(BackupMixin, VideoConfigs):
    def __init__(self, path, *, initialize_schema=True, check_same_thread=True):
        self.path = Path(path).absolute()
        if self.path.suffix.lower() not in ('.sqlite3', '.xueji'):
            raise ValueError('资料库只能使用 .sqlite3 或 .xueji 文件，不能写入视频文件。')
        existed = self.path.exists()
        if existed and initialize_schema:
            with self.path.open('rb') as existing:
                if existing.read(16) != b'SQLite format 3\x00':
                    raise ValueError('该位置已存在非资料库文件，已拒绝覆盖。请更换数据目录。')
        if initialize_schema or not existed:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=check_same_thread)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('PRAGMA busy_timeout=5000')
        self.db.execute('PRAGMA temp_store=MEMORY')
        self.db.execute('PRAGMA cache_size=-16384')
        if initialize_schema or not existed:
            try:
                self.db.execute('PRAGMA journal_mode=WAL')
                self.db.execute('PRAGMA synchronous=NORMAL')
            except sqlite3.OperationalError:
                pass
        else:
            try:
                self.db.execute('PRAGMA synchronous=NORMAL')
            except sqlite3.OperationalError:
                pass
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if version and version not in VERSION_TABLES:
            self.db.close()
            raise ValueError('数据库版本不受支持，请使用创建该存档的软件版本。')
        if existed and version == 0:
            foreign = self.db.execute(
                "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
            ).fetchone()
            if foreign is not None:
                self.db.close()
                raise ValueError('该位置已存在非学迹数据库文件，已拒绝修改。请更换数据目录。')
        if initialize_schema or version != SCHEMA_VERSION:
            self.db.executescript(SCHEMA)
        self._search_index = SearchIndex(self.path, guard=self.is_source_location)

    def close(self, *, checkpoint=True):
        search_idx = getattr(self, '_search_index', None)
        if search_idx is not None:
            try:
                search_idx.close()
            except Exception:
                pass
        if checkpoint:
            try:
                self.db.execute('PRAGMA optimize')
            except sqlite3.Error:
                pass
            try:
                self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            except sqlite3.Error:
                pass
        self.db.close()

    def add_source(self, name, root):
        with self.db:
            return self.db.execute(
                'INSERT INTO sources(name,root) VALUES (?,?)',
                (required_name(name), normalize_root(root)),
            ).lastrowid

    def update_source(self, source_id, name, root):
        with self.db:
            self.db.execute(
                'UPDATE sources SET name=?,root=? WHERE id=?',
                (required_name(name), normalize_root(root), source_id),
            )

    def sources(self):
        return [dict(row) for row in self.db.execute('''SELECT s.*, COUNT(v.id) AS count
             FROM sources s LEFT JOIN videos v ON v.source_id=s.id GROUP BY s.id ORDER BY s.id''')]

    def source_names(self):
        return {sid: name for sid, name in self.db.execute('SELECT id, name FROM sources')}

    def source(self, source_id):
        row = self.db.execute('SELECT * FROM sources WHERE id=?', (source_id,)).fetchone()
        if row is None:
            raise ValueError('资料源不存在。')
        return dict(row)

    def delete_source(self, source_id):
        with self.db:
            self.db.execute('DELETE FROM sources WHERE id=?', (source_id,))
        self._search_index.invalidate()

    def delete_folder_tree(self, source_id, relative_path):
        """Remove a folder and all archived descendants/metadata under source_id in one transaction."""
        rel = normalize_relative(relative_path)
        p_start, p_end = _folder_bounds(rel)
        with self.db:
            for table, col in (
                ('videos', 'relative_path'),
                ('directories', 'relative_path'),
                ('folder_marks', 'path'),
                ('folder_tags', 'path'),
                ('folder_opens', 'path'),
                ('folder_like_bonus', 'path'),
            ):
                self.db.execute(
                    f'DELETE FROM {table} WHERE source_id=? AND '
                    f'({col}=? COLLATE NOCASE OR ({col}>=? COLLATE NOCASE AND {col}<? COLLATE NOCASE))',
                    (source_id, rel, p_start, p_end),
                )
        self._search_index.invalidate()

    @staticmethod
    def _is_ascii_nocase_safe(value):
        return all(ord(c) < 128 or not c.isalpha() or c.lower() == c.upper() for c in value)

    @staticmethod
    def _normalize_scan_rows(source_id, entries):
        normalized_entries = []
        validated = []
        for e in entries:
            rel = normalize_relative(e.relative_path)
            name = rel.rsplit('/', 1)[-1]
            validated.append((source_id, rel, name, e.size, e.modified))
            normalized_entries.append((
                rel, e.size, e.modified,
                getattr(e, 'duration', 0) or 0,
                getattr(e, 'width', 0) or 0,
                getattr(e, 'height', 0) or 0,
            ))
        folder_paths = {normalize_relative(folder) for folder in getattr(entries, 'folders', ())}
        for _, relative, *_ in validated:
            parts = relative.split('/')[:-1]
            folder_paths.update('/'.join(parts[:i]) for i in range(1, len(parts) + 1))
        return validated, normalized_entries, folder_paths

    def relocate_source_root(self, source_id, new_root, *, modified_updates=None):
        """Update a source root after an explicit disk move, syncing mtimes on cross-FS moves."""
        self.source(source_id)
        norm_root = normalize_root(new_root)
        mod_map = modified_updates or {}
        with self.db:
            self.db.execute('UPDATE sources SET root=? WHERE id=?', (norm_root, source_id))
            rows = self.db.execute(
                'SELECT id, relative_path, size, modified FROM videos WHERE source_id=?',
                (source_id,),
            ).fetchall()
            if mod_map:
                for vid, rel, size, mod in rows:
                    entry = mod_map.get(rel.casefold())
                    if entry is None:
                        continue
                    expected_size, new_mtime = entry
                    if size == expected_size and mod != new_mtime:
                        self.db.execute(
                            'UPDATE thumbnails SET modified=? WHERE video_id=? AND size=? AND modified=?',
                            (new_mtime, vid, size, mod),
                        )
                        self.db.execute(
                            'UPDATE playback SET modified=? WHERE video_id=? AND size=? AND modified=?',
                            (new_mtime, vid, size, mod),
                        )
                        self.db.execute(
                            'UPDATE media_info SET modified=? WHERE video_id=? AND size=? AND modified=?',
                            (new_mtime, vid, size, mod),
                        )
                        self.db.execute('UPDATE videos SET modified=? WHERE id=?', (new_mtime, vid))
        return {'moved_videos': len(rows), 'new_videos': 0}

    def merge_source_into(self, source_id, target_source_id, dest_prefix, *,
                          modified_updates=None, scanned_entries=None, scanned_folders=None):
        """Atomically merge source_id into target_source_id under dest_prefix, preserving video IDs and metadata."""
        if int(source_id) == int(target_source_id):
            raise ValueError('不能将资料源合并到自身。')
        self.source(source_id)
        target_source = self.source(target_source_id)
        dest_prefix = normalize_relative(dest_prefix)
        target_name = target_source['name']
        mod_map = modified_updates or {}

        validated_entries = []
        normalized_media = []
        norm_scanned_folders = set()
        if scanned_entries:
            validated_entries, normalized_media, entry_folders = self._normalize_scan_rows(
                target_source_id, scanned_entries
            )
            norm_scanned_folders.update(entry_folders)
        if scanned_folders:
            norm_scanned_folders.update(normalize_relative(f) for f in scanned_folders if f)

        parts = dest_prefix.split('/')
        prefix_ancestors = ['/'.join(parts[:i]) for i in range(1, len(parts) + 1)]

        with self.db:
            rows = self.db.execute(
                'SELECT id, relative_path, size, modified FROM videos WHERE source_id=?',
                (source_id,),
            ).fetchall()
            rel_map = {}
            for vid, old_rel, size, mod in rows:
                new_rel = f'{dest_prefix}/{old_rel}'
                new_mod = mod
                upd = mod_map.get(old_rel.casefold())
                if upd is not None and upd[0] == size:
                    new_mod = upd[1]
                self.db.execute(
                    'DELETE FROM videos WHERE source_id=? AND relative_path=? AND missing=1 AND id!=?',
                    (target_source_id, new_rel, vid),
                )
                self.db.execute(
                    '''UPDATE thumbnails SET relative_path=?,
                       modified=CASE WHEN size=? AND modified=? THEN ? ELSE modified END
                       WHERE video_id=?''',
                    (new_rel, size, mod, new_mod, vid),
                )
                self.db.execute(
                    '''UPDATE playback SET relative_path=?,
                       modified=CASE WHEN size=? AND modified=? THEN ? ELSE modified END
                       WHERE video_id=?''',
                    (new_rel, size, mod, new_mod, vid),
                )
                if new_mod != mod:
                    self.db.execute(
                        'UPDATE media_info SET modified=? WHERE video_id=? AND size=? AND modified=?',
                        (new_mod, vid, size, mod),
                    )
                self.db.execute(
                    'UPDATE videos SET source_id=?, relative_path=?, modified=? WHERE id=?',
                    (target_source_id, new_rel, new_mod, vid),
                )
                rel_map[vid] = new_rel

            migrated_ids = list(rel_map.keys())
            for start in range(0, len(migrated_ids), 500):
                chunk = migrated_ids[start:start + 500]
                marks = ','.join('?' for _ in chunk)
                cfg_rows = self.db.execute(
                    f'SELECT video_id, document FROM video_configs WHERE video_id IN ({marks})',
                    chunk,
                ).fetchall()
                cfg_updates = []
                for vid, doc in cfg_rows:
                    try:
                        data = json.loads(doc)
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(data, dict):
                        continue
                    data['source'] = target_name
                    data['video'] = rel_map[vid]
                    cfg_updates.append((json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), vid))
                if cfg_updates:
                    self.db.executemany('UPDATE video_configs SET document=? WHERE video_id=?', cfg_updates)

            if rel_map:
                self.db.executemany(
                    'UPDATE milk_logs SET source_name=?, relative_path=? WHERE video_id=?',
                    [(target_name, new_rel, vid) for vid, new_rel in rel_map.items()],
                )

            self.db.executemany(
                'INSERT INTO directories(source_id,relative_path) VALUES (?,?) '
                'ON CONFLICT(source_id,relative_path) DO UPDATE SET missing=0',
                [(target_source_id, p) for p in prefix_ancestors],
            )

            dir_rows = self.db.execute(
                'SELECT relative_path, missing FROM directories WHERE source_id=?',
                (source_id,),
            ).fetchall()
            if dir_rows:
                self.db.executemany(
                    '''INSERT INTO directories(source_id, relative_path, missing) VALUES (?,?,?)
                       ON CONFLICT(source_id, relative_path) DO UPDATE SET
                       missing=MIN(directories.missing, excluded.missing)''',
                    [(target_source_id, f'{dest_prefix}/{rel}', miss) for rel, miss in dir_rows],
                )
                self.db.execute('DELETE FROM directories WHERE source_id=?', (source_id,))

            fm_rows = self.db.execute(
                'SELECT path, favorite, pinned FROM folder_marks WHERE source_id=?',
                (source_id,),
            ).fetchall()
            if fm_rows:
                self.db.executemany(
                    'INSERT OR REPLACE INTO folder_marks(source_id, path, favorite, pinned) VALUES (?,?,?,?)',
                    [(target_source_id, f'{dest_prefix}/{p}', fav, pin) for p, fav, pin in fm_rows],
                )
                self.db.execute('DELETE FROM folder_marks WHERE source_id=?', (source_id,))

            ft_rows = self.db.execute(
                'SELECT path, tag FROM folder_tags WHERE source_id=?',
                (source_id,),
            ).fetchall()
            if ft_rows:
                self.db.executemany(
                    'INSERT OR IGNORE INTO folder_tags(source_id, path, tag) VALUES (?,?,?)',
                    [(target_source_id, f'{dest_prefix}/{p}', tag) for p, tag in ft_rows],
                )
                self.db.execute('DELETE FROM folder_tags WHERE source_id=?', (source_id,))

            fo_rows = self.db.execute(
                'SELECT path, opens FROM folder_opens WHERE source_id=?',
                (source_id,),
            ).fetchall()
            if fo_rows:
                self.db.executemany(
                    'INSERT OR REPLACE INTO folder_opens(source_id, path, opens) VALUES (?,?,?)',
                    [(target_source_id, f'{dest_prefix}/{p}', opens) for p, opens in fo_rows],
                )
                self.db.execute('DELETE FROM folder_opens WHERE source_id=?', (source_id,))

            fl_rows = self.db.execute(
                'SELECT path, extra FROM folder_like_bonus WHERE source_id=?',
                (source_id,),
            ).fetchall()
            if fl_rows:
                self.db.executemany(
                    'INSERT OR REPLACE INTO folder_like_bonus(source_id, path, extra) VALUES (?,?,?)',
                    [(target_source_id, f'{dest_prefix}/{p}', extra) for p, extra in fl_rows],
                )
                self.db.execute('DELETE FROM folder_like_bonus WHERE source_id=?', (source_id,))

            before_count = self.db.execute(
                'SELECT COUNT(*) FROM videos WHERE source_id=?',
                (target_source_id,),
            ).fetchone()[0]
            if norm_scanned_folders:
                self.db.executemany(
                    'INSERT INTO directories(source_id,relative_path) VALUES (?,?) '
                    'ON CONFLICT(source_id,relative_path) DO UPDATE SET missing=0',
                    [(target_source_id, p) for p in sorted(norm_scanned_folders, key=str.casefold)],
                )
            if validated_entries:
                existing_target = {
                    rel.casefold(): vid
                    for vid, rel in self.db.execute(
                        'SELECT id, relative_path FROM videos WHERE source_id=?',
                        (target_source_id,),
                    )
                }
                to_rename = []
                to_upsert = []
                for row in validated_entries:
                    _, rel, name, size, mod = row
                    vid_existing = existing_target.get(rel.casefold())
                    if vid_existing is not None:
                        to_rename.append((rel, name, size, mod, vid_existing))
                    else:
                        to_upsert.append(row)
                if to_rename:
                    self.db.executemany(
                        'UPDATE videos SET relative_path=?,name=?,size=?,modified=?,missing=0 WHERE id=?',
                        to_rename,
                    )
                if to_upsert:
                    self.db.executemany(
                        '''INSERT INTO videos(source_id,relative_path,name,size,modified)
                           VALUES (?,?,?,?,?) ON CONFLICT(source_id,relative_path) DO UPDATE SET
                           name=excluded.name,size=excluded.size,modified=excluded.modified,missing=0''',
                        to_upsert,
                    )
                self._cache_normalized_media_info(target_source_id, normalized_media)
            after_count = self.db.execute(
                'SELECT COUNT(*) FROM videos WHERE source_id=?',
                (target_source_id,),
            ).fetchone()[0]
            new_videos = max(0, after_count - before_count)

            remaining = self.db.execute('SELECT COUNT(*) FROM videos WHERE source_id=?', (source_id,)).fetchone()[0]
            if remaining:
                raise RuntimeError('资料源仍有未迁移的视频记录，已中止合并。')
            self.db.execute('DELETE FROM sources WHERE id=?', (source_id,))
        self._search_index.invalidate()
        return {'moved_videos': len(rel_map), 'new_videos': new_videos}

    def apply_folder_scans(self, source_id, folder_snapshots):
        """Apply partial scans scoped strictly to the given subfolders of source_id in one transaction."""
        self.source(source_id)
        if not folder_snapshots:
            return {'found': 0, 'new': 0, 'missing': 0, 'folders': [], 'skipped': 0, 'new_video_ids': []}

        prepared = []
        total_found = 0
        total_skipped = 0
        for raw_folder, entries in folder_snapshots:
            folder_rel = normalize_relative(raw_folder)
            folder_cf = folder_rel.casefold()
            validated, normalized_entries, entry_folders = self._normalize_scan_rows(source_id, entries)
            for _, rel, *_ in validated:
                if not rel.casefold().startswith(folder_cf + '/'):
                    raise ValueError(f'扫描结果路径「{rel}」超出了目标文件夹「{folder_rel}」。')
            parts = folder_rel.split('/')
            folder_paths = {'/'.join(parts[:i]) for i in range(1, len(parts) + 1)}
            for f in entry_folders:
                f_cf = f.casefold()
                if f_cf == folder_cf or f_cf.startswith(folder_cf + '/') or folder_cf.startswith(f_cf + '/'):
                    folder_paths.add(f)
            total_found += len(validated)
            total_skipped += getattr(entries, 'skipped', 0)
            prepared.append((folder_rel, folder_cf, validated, normalized_entries, folder_paths))

        new_video_ids = []
        total_scoped_missing = 0
        with self.db:
            for folder_rel, folder_cf, validated, normalized_entries, folder_paths in prepared:
                ascii_safe = self._is_ascii_nocase_safe(folder_rel)
                if ascii_safe:
                    p_start, p_end = _folder_bounds(folder_rel)
                    video_sql = (
                        'SELECT id,relative_path,name,size,modified,missing FROM videos '
                        'WHERE source_id=? AND relative_path>=? COLLATE NOCASE AND relative_path<? COLLATE NOCASE'
                    )
                    video_args = (source_id, p_start, p_end)
                    dir_sql = (
                        'SELECT relative_path,missing FROM directories WHERE source_id=? AND '
                        '(relative_path=? COLLATE NOCASE OR (relative_path>=? COLLATE NOCASE AND relative_path<? COLLATE NOCASE))'
                    )
                    dir_args = (source_id, folder_rel, p_start, p_end)
                else:
                    video_sql = 'SELECT id,relative_path,name,size,modified,missing FROM videos WHERE source_id=?'
                    video_args = (source_id,)
                    dir_sql = 'SELECT relative_path,missing FROM directories WHERE source_id=?'
                    dir_args = (source_id,)

                existing_videos = {
                    rel.casefold(): (vid, rel, name, size, mod, missing)
                    for vid, rel, name, size, mod, missing in self.db.execute(video_sql, video_args)
                    if rel.casefold().startswith(folder_cf + '/')
                }
                seen_videos = {rel.casefold() for _, rel, *_ in validated}
                vanished_vids = [
                    (vid,) for key, (vid, _, _, _, _, missing) in existing_videos.items()
                    if missing == 0 and key not in seen_videos
                ]
                if vanished_vids:
                    self.db.executemany('UPDATE videos SET missing=1 WHERE id=?', vanished_vids)

                existing_media = {}
                existing_vids = [v[0] for v in existing_videos.values()]
                for start in range(0, len(existing_vids), 500):
                    chunk = existing_vids[start:start + 500]
                    marks = ','.join('?' for _ in chunk)
                    for vid, msize, mmod, mdur, mw, mh in self.db.execute(
                        f'SELECT video_id, size, modified, duration, width, height FROM media_info WHERE video_id IN ({marks})',
                        chunk,
                    ):
                        existing_media[vid] = (msize, mmod, mdur, mw, mh)

                to_upsert = []
                to_rename_update = []
                media_dirty = []
                newly_added_keys = set()
                for row, m_entry in zip(validated, normalized_entries):
                    _, rel, name, size, mod = row
                    key = rel.casefold()
                    prev = existing_videos.get(key)
                    if prev is None:
                        to_upsert.append(row)
                        media_dirty.append(m_entry)
                        newly_added_keys.add(key)
                    else:
                        vid, prev_rel, prev_name, prev_size, prev_mod, prev_missing = prev
                        if prev_rel != rel:
                            to_rename_update.append((rel, name, size, mod, vid))
                        elif prev_name != name or prev_size != size or prev_mod != mod or prev_missing != 0:
                            to_upsert.append(row)
                        em = existing_media.get(vid)
                        _, _, _, dur, w, h = m_entry
                        if em != (size, mod, dur, w, h):
                            media_dirty.append(m_entry)
                if to_rename_update:
                    self.db.executemany(
                        'UPDATE videos SET relative_path=?,name=?,size=?,modified=?,missing=0 WHERE id=?',
                        to_rename_update,
                    )
                if to_upsert:
                    self.db.executemany('''INSERT INTO videos(source_id,relative_path,name,size,modified)
                        VALUES (?,?,?,?,?) ON CONFLICT(source_id,relative_path) DO UPDATE SET
                        name=excluded.name,size=excluded.size,modified=excluded.modified,missing=0''', to_upsert)

                seen_folders = {p.casefold() for p in folder_paths}
                existing_dirs = {
                    rel.casefold(): (rel, missing)
                    for rel, missing in self.db.execute(dir_sql, dir_args)
                    if rel.casefold() == folder_cf or rel.casefold().startswith(folder_cf + '/')
                }
                vanished_dirs = [
                    (source_id, rel) for key, (rel, missing) in existing_dirs.items()
                    if missing == 0 and key not in seen_folders
                ]
                if vanished_dirs:
                    self.db.executemany('UPDATE directories SET missing=1 WHERE source_id=? AND relative_path=?', vanished_dirs)
                dirs_to_upsert = [
                    (source_id, path) for path in folder_paths
                    if path.casefold() not in existing_dirs or existing_dirs[path.casefold()][1] != 0
                ]
                if dirs_to_upsert:
                    self.db.executemany('''INSERT INTO directories(source_id,relative_path) VALUES (?,?)
                        ON CONFLICT(source_id,relative_path) DO UPDATE SET missing=0''', dirs_to_upsert)

                if media_dirty:
                    self._cache_normalized_media_info(source_id, media_dirty)
                if newly_added_keys:
                    for vid, rel, *_ in self.db.execute(video_sql, video_args):
                        if rel.casefold() in newly_added_keys:
                            new_video_ids.append(vid)
                total_scoped_missing += sum(1 for key in existing_videos if key not in seen_videos)

            self.db.execute(
                'UPDATE sources SET last_scan=? WHERE id=?',
                (datetime.now().isoformat(timespec='seconds'), source_id),
            )
        self._search_index.invalidate()
        unique_new_ids = list(dict.fromkeys(new_video_ids))
        return {
            'found': total_found,
            'new': len(unique_new_ids),
            'missing': total_scoped_missing,
            'folders': [p[0] for p in prepared],
            'skipped': total_skipped,
            'new_video_ids': unique_new_ids,
        }

    def apply_scan(self, source_id, entries):
        self.source(source_id)
        validated, normalized_entries, folder_paths = self._normalize_scan_rows(source_id, entries)

        seen_videos = {rel.casefold() for _, rel, *_ in validated}
        seen_folders = {p.casefold() for p in folder_paths}

        with self.db:
            existing_videos = {
                rel.casefold(): (vid, rel, name, size, mod, missing)
                for vid, rel, name, size, mod, missing in self.db.execute(
                    'SELECT id,relative_path,name,size,modified,missing FROM videos WHERE source_id=?',
                    (source_id,),
                )
            }
            old_count = len(existing_videos)
            vanished_vids = [(vid,) for key, (vid, _, _, _, _, missing) in existing_videos.items()
                             if missing == 0 and key not in seen_videos]
            if vanished_vids:
                self.db.executemany('UPDATE videos SET missing=1 WHERE id=?', vanished_vids)

            existing_media = {
                vid: (msize, mmod, mdur, mw, mh)
                for vid, msize, mmod, mdur, mw, mh in self.db.execute(
                    '''SELECT m.video_id, m.size, m.modified, m.duration, m.width, m.height
                       FROM media_info m JOIN videos v ON v.id=m.video_id WHERE v.source_id=?''',
                    (source_id,),
                )
            }
            to_upsert = []
            to_rename_update = []
            media_dirty = []
            for row, m_entry in zip(validated, normalized_entries):
                _, rel, name, size, mod = row
                prev = existing_videos.get(rel.casefold())
                if prev is None:
                    to_upsert.append(row)
                    media_dirty.append(m_entry)
                else:
                    vid, prev_rel, prev_name, prev_size, prev_mod, prev_missing = prev
                    if prev_rel != rel:
                        # Update by id to prevent Unicode casefold vs SQLite ASCII NOCASE duplicate rows.
                        to_rename_update.append((rel, name, size, mod, vid))
                    elif prev_name != name or prev_size != size or prev_mod != mod or prev_missing != 0:
                        to_upsert.append(row)
                    em = existing_media.get(vid)
                    _, _, _, dur, w, h = m_entry
                    if em != (size, mod, dur, w, h):
                        media_dirty.append(m_entry)
            if to_rename_update:
                self.db.executemany(
                    'UPDATE videos SET relative_path=?,name=?,size=?,modified=?,missing=0 WHERE id=?',
                    to_rename_update,
                )
            if to_upsert:
                self.db.executemany('''INSERT INTO videos(source_id,relative_path,name,size,modified)
                    VALUES (?,?,?,?,?) ON CONFLICT(source_id,relative_path) DO UPDATE SET
                    name=excluded.name,size=excluded.size,modified=excluded.modified,missing=0''', to_upsert)

            existing_dirs = {
                rel.casefold(): (rel, missing)
                for rel, missing in self.db.execute(
                    'SELECT relative_path,missing FROM directories WHERE source_id=?', (source_id,)
                )
            }
            vanished_dirs = [(source_id, rel) for key, (rel, missing) in existing_dirs.items()
                             if missing == 0 and key not in seen_folders]
            if vanished_dirs:
                self.db.executemany('UPDATE directories SET missing=1 WHERE source_id=? AND relative_path=?', vanished_dirs)
            dirs_to_upsert = [(source_id, path) for path in folder_paths
                              if path.casefold() not in existing_dirs or existing_dirs[path.casefold()][1] != 0]
            if dirs_to_upsert:
                self.db.executemany('''INSERT INTO directories(source_id,relative_path) VALUES (?,?)
                    ON CONFLICT(source_id,relative_path) DO UPDATE SET missing=0''', dirs_to_upsert)

            if media_dirty:
                self._cache_normalized_media_info(source_id, media_dirty)
            self.db.execute('UPDATE sources SET last_scan=? WHERE id=?',
                            (datetime.now().isoformat(timespec='seconds'), source_id))
            total, missing = self.db.execute(
                'SELECT COUNT(*),COALESCE(SUM(missing),0) FROM videos WHERE source_id=?', (source_id,)
            ).fetchone()
        self._search_index.invalidate()
        return {'found': len(entries), 'new': total - old_count, 'missing': missing}

    _media_join = ' LEFT JOIN media_info m ON m.video_id=v.id AND m.size=v.size AND m.modified=v.modified'

    def _cache_normalized_media_info(self, sid, rows):
        payload = [
            (dur, w, h, sid, rel, size, mod)
            for rel, size, mod, dur, w, h in rows
            if (dur > 0 or w > 0) and math.isfinite(dur) and dur >= 0 and w >= 0 and h >= 0
        ]
        if payload:
            self.db.executemany('''INSERT OR REPLACE INTO media_info
                SELECT id,size,modified,?,?,? FROM videos WHERE source_id=? AND relative_path=? AND size=? AND modified=?''',
                payload)

    def cache_media_info(self, sid, entries):
        normalized = [
            (normalize_relative(e.relative_path), e.size, e.modified,
             getattr(e, 'duration', 0) or 0, getattr(e, 'width', 0) or 0, getattr(e, 'height', 0) or 0)
            for e in entries
        ]
        if self.db.in_transaction:
            self._cache_normalized_media_info(sid, normalized)
        else:
            with self.db:
                self._cache_normalized_media_info(sid, normalized)

    def media_cache(self, source_id):
        rows = self.db.execute('''SELECT v.relative_path,v.size,v.modified,m.duration,m.width,m.height
            FROM videos v JOIN media_info m ON m.video_id=v.id AND m.size=v.size AND m.modified=v.modified
            WHERE v.source_id=?''', (source_id,))
        return {(rel.casefold(), size, mod): (dur, w, h) for rel, size, mod, dur, w, h in rows}

    def missing_media_info_count(self, source_id=None, folder=''):
        sql = '''SELECT v.relative_path FROM videos v
                 LEFT JOIN media_info m ON m.video_id=v.id AND m.size=v.size AND m.modified=v.modified
                 WHERE v.missing=0 AND (m.video_id IS NULL OR m.duration<=0 OR m.width<=0 OR m.height<=0)'''
        args = ()
        if source_id is not None:
            sql += ' AND v.source_id=?'
            args = (source_id,)
        folder_cf = normalize_relative(folder).casefold() if folder else ''
        count = 0
        for (rel,) in self.db.execute(sql, args):
            if source_id is not None and rel.rpartition('/')[0].casefold() != folder_cf:
                continue
            count += 1
        return count

    @staticmethod
    def _sort_rows_in_memory(rows, sort=None, sort_desc=False):
        if sort == 'opens':
            rows.sort(key=lambda r: (r.get('opens', 0), r['name'].casefold()), reverse=not sort_desc)
        elif sort == 'size':
            rows.sort(key=lambda r: (r.get('size', 0), r['name'].casefold()), reverse=not sort_desc)
        elif sort == 'modified':
            rows.sort(key=lambda r: (r.get('modified', 0), r['name'].casefold()), reverse=not sort_desc)
        elif sort == 'duration':
            rows.sort(key=lambda r: (r.get('duration') or 0, r['name'].casefold()), reverse=not sort_desc)
        elif sort == 'favorite':
            rows.sort(key=lambda r: r['name'].casefold())
            rows.sort(key=lambda r: r.get('favorite', 0), reverse=not sort_desc)
        elif sort == 'name' and not sort_desc:
            rows.sort(key=lambda r: r['name'].casefold())
            rows.sort(key=lambda r: -r.get('favorite', 0))
        else:
            rows.sort(key=lambda r: r['name'].casefold(), reverse=bool(sort_desc))
        return rows

    def videos(self, query='', source_id=None, folder=None, collection_id=None, tag=None, state=None,
               favorite=False, recursive=True, *, video_ids=None, include_missing=True, limit=None, offset=0,
               sort=None, sort_desc=False, with_total=False):
        if video_ids is not None:
            id_list = list(dict.fromkeys(int(x) for x in video_ids))
            if not id_list:
                return ([], 0) if with_total else []
            if len(id_list) > 500:
                merged = []
                for start in range(0, len(id_list), 500):
                    merged.extend(self.videos(
                        query=query, source_id=source_id, folder=folder, collection_id=collection_id,
                        tag=tag, state=state, favorite=favorite, recursive=recursive,
                        video_ids=id_list[start:start + 500], include_missing=include_missing,
                        sort=sort, sort_desc=sort_desc,
                    ))
                if collection_id is None:
                    if sort == 'milk':
                        milk_map = self.milk_counts_map([r['id'] for r in merged])
                        for r in merged:
                            yc, tc = milk_map.get(r['id'], (0, 0))
                            r['_milk_sort'] = (yc, tc)
                        merged.sort(
                            key=lambda r: (r['_milk_sort'][0], r['_milk_sort'][1], r['name'].casefold()),
                            reverse=not sort_desc,
                        )
                        for r in merged:
                            r.pop('_milk_sort', None)
                    else:
                        self._sort_rows_in_memory(merged, sort=sort, sort_desc=sort_desc)
                total = len(merged)
                if offset:
                    merged = merged[max(0, int(offset)):]
                if limit is not None:
                    merged = merged[:max(0, int(limit))]
                return (merged, total) if with_total else merged
        else:
            id_list = None

        q_clean = query.strip()
        use_fts = False
        if q_clean and len(q_clean) >= 3 and getattr(self, '_search_index', None) is not None:
            fts_ids = self._search_index.query_ids(self.db, q_clean)
            if fts_ids is not None:
                if not fts_ids:
                    return ([], 0) if with_total else []
                was_in_tx = self.db.in_transaction
                self.db.execute('CREATE TEMP TABLE IF NOT EXISTS _fts_hits(id INTEGER PRIMARY KEY)')
                self.db.execute('DELETE FROM temp._fts_hits')
                self.db.executemany('INSERT OR IGNORE INTO temp._fts_hits(id) VALUES (?)', [(int(x),) for x in fts_ids])
                if not was_in_tx and self.db.in_transaction:
                    self.db.commit()
                use_fts = True

        filter_joins = ''
        where, where_args = [], []
        if id_list is not None:
            marks = ','.join('?' for _ in id_list)
            where.append(f'v.id IN ({marks})')
            where_args.extend(id_list)
        if use_fts:
            filter_joins += ' JOIN temp._fts_hits fh ON fh.id=v.id'
        if favorite:
            filter_joins += ' JOIN favorites fav ON fav.video_id=v.id'
        if not include_missing:
            where.append('v.missing=0')
        if collection_id is not None:
            filter_joins += ' JOIN collection_items ci ON ci.video_id=v.id'
            where.append('ci.collection_id=?')
            where_args.append(collection_id)
        if tag:
            filter_joins += ' JOIN tags tf ON tf.video_id=v.id'
            where.append('tf.tag=? COLLATE NOCASE')
            where_args.append(tag)
        if source_id is not None:
            where.append('v.source_id=?')
            where_args.append(source_id)
        folder_norm = normalize_relative(folder) if folder else ''
        if folder_norm:
            p_start, p_end = _folder_bounds(folder_norm)
            where.append('v.relative_path>=? COLLATE NOCASE AND v.relative_path<? COLLATE NOCASE')
            where_args.extend([p_start, p_end])
        if not recursive:
            where.append("instr(substr(v.relative_path,?),'/')=0")
            where_args.append(len(folder_norm) + 2 if folder_norm else 1)
        if state in STATES:
            where.append('v.state=?')
            where_args.append(state)
        if q_clean and not use_fts:
            needle = '%' + q_clean.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
            where.append("""(v.name LIKE ? ESCAPE '!' OR v.relative_path LIKE ? ESCAPE '!'
              OR v.notes LIKE ? ESCAPE '!' OR EXISTS
              (SELECT 1 FROM tags t WHERE t.video_id=v.id AND t.tag LIKE ? ESCAPE '!'))""")
            where_args.extend([needle] * 4)

        where_sql = (' WHERE ' + ' AND '.join(where)) if where else ''
        total = 0
        if with_total:
            total = int(self.db.execute('SELECT COUNT(*) FROM videos v' + filter_joins + where_sql, where_args).fetchone()[0])

        cover_column = 't.video_id AS cover_id,' if favorite else ''
        extra_joins = (
            filter_joins
            + ' JOIN sources s ON s.id=v.source_id'
            + ' LEFT JOIN video_opens vo ON vo.video_id=v.id'
            + ('' if favorite else ' LEFT JOIN favorites fav ON fav.video_id=v.id')
            + ' LEFT JOIN video_like_bonus vlb ON vlb.video_id=fav.video_id'
            + self._media_join
        )
        if favorite:
            extra_joins += self._thumbnail_join

        select_args = []
        if collection_id is not None:
            order_by = 'ci.position,v.id'
        elif sort == 'milk':
            y_start, y_end = _year_bounds(datetime.now().year)
            extra_joins += ''' LEFT JOIN (
                SELECT video_id,
                       COALESCE(SUM(CASE WHEN recorded_at>=? AND recorded_at<? THEN 1 ELSE 0 END), 0) AS milk_year,
                       COUNT(*) AS milk_total
                FROM milk_logs WHERE video_id IS NOT NULL GROUP BY video_id
            ) mlk ON mlk.video_id=v.id'''
            select_args.extend([y_start, y_end])
            d = 'ASC' if sort_desc else 'DESC'
            order_by = f'COALESCE(mlk.milk_year,0) {d},COALESCE(mlk.milk_total,0) {d},v.name COLLATE NOCASE {d},v.id ASC'
        elif sort == 'opens':
            d = 'ASC' if sort_desc else 'DESC'
            order_by = f'opens {d},v.name COLLATE NOCASE {d},v.id ASC'
        elif sort == 'size':
            d = 'ASC' if sort_desc else 'DESC'
            order_by = f'v.size {d},v.name COLLATE NOCASE {d},v.id ASC'
        elif sort == 'modified':
            d = 'ASC' if sort_desc else 'DESC'
            order_by = f'v.modified {d},v.name COLLATE NOCASE {d},v.id ASC'
        elif sort == 'duration':
            d = 'ASC' if sort_desc else 'DESC'
            order_by = f'COALESCE(m.duration,0) {d},v.name COLLATE NOCASE {d},v.id ASC'
        elif sort == 'favorite':
            order_by = 'favorite ASC,v.name COLLATE NOCASE ASC,v.id ASC' if sort_desc else 'favorite DESC,v.name COLLATE NOCASE ASC,v.id ASC'
        elif sort == 'name' and not sort_desc:
            order_by = 'favorite DESC,v.name COLLATE NOCASE ASC,v.id ASC'
        else:
            order_by = 'v.name COLLATE NOCASE DESC,v.id ASC' if sort_desc else 'v.name COLLATE NOCASE ASC,v.id ASC'

        sql = (
            f'SELECT v.*,m.duration,m.width,m.height,COALESCE(vo.opens,0) AS opens,{cover_column}s.name AS source_name,s.root,'
            f'CASE WHEN fav.video_id IS NOT NULL THEN 1+COALESCE(vlb.extra,0) ELSE 0 END AS favorite '
            f'FROM videos v{extra_joins}{where_sql} ORDER BY {order_by}'
        )
        limit_args = []
        if limit is not None:
            sql += ' LIMIT ? OFFSET ?'
            limit_args.extend([max(0, int(limit)), max(0, int(offset))])

        rows = [dict(row) for row in self.db.execute(sql, [*select_args, *where_args, *limit_args])]
        if rows:
            row_ids = [r['id'] for r in rows]
            tag_map = {}
            for start in range(0, len(row_ids), 500):
                chunk = row_ids[start:start + 500]
                marks = ','.join('?' for _ in chunk)
                for vid, tag_val in self.db.execute(
                    f'SELECT video_id,tag FROM tags WHERE video_id IN ({marks}) ORDER BY rowid',
                    chunk,
                ):
                    tag_map.setdefault(vid, []).append(tag_val)
            for r in rows:
                r['tags'] = tag_map.get(r['id'], [])
        return (rows, total) if with_total else rows

    def videos_by_ids(self, video_ids, *, include_missing=True):
        """Batch fetch videos by ID preserving the caller's requested ID order."""
        ids = [int(x) for x in dict.fromkeys(video_ids)]
        if not ids:
            return []
        by_id = {r['id']: r for r in self.videos(video_ids=ids, include_missing=include_missing)}
        return [by_id[vid] for vid in ids if vid in by_id]

    def video(self, video_id):
        row = self.db.execute(
            '''SELECT v.*,m.duration,m.width,m.height,s.root,s.name AS source_name,
               COALESCE(vo.opens,0) AS opens,
               CASE WHEN fav.video_id IS NOT NULL THEN 1+COALESCE(vlb.extra,0) ELSE 0 END AS favorite
               FROM videos v
               JOIN sources s ON v.source_id=s.id
               LEFT JOIN video_opens vo ON vo.video_id=v.id
               LEFT JOIN favorites fav ON fav.video_id=v.id
               LEFT JOIN video_like_bonus vlb ON vlb.video_id=fav.video_id'''
            + self._media_join + ' WHERE v.id=?',
            (video_id,),
        ).fetchone()
        if row is None:
            raise ValueError('视频存档不存在。')
        result = dict(row)
        result['tags'] = [r[0] for r in self.db.execute('SELECT tag FROM tags WHERE video_id=? ORDER BY rowid', (video_id,))]
        return result

    def edit_video(self, video_id, tags, notes, state):
        if state not in STATES:
            raise ValueError('学习状态无效。')
        tags = clean_tags(tags)
        with self.db:
            updated = self.db.execute('UPDATE videos SET notes=?,state=? WHERE id=?', (notes, state, video_id)).rowcount
            if not updated:
                raise ValueError('视频存档不存在。')
            self.db.execute('DELETE FROM tags WHERE video_id=?', (video_id,))
            self.db.executemany('INSERT INTO tags(video_id,tag) VALUES (?,?)', [(video_id, t) for t in tags])
        self._search_index.upsert_videos(self.db, [video_id])

    def set_video_tags(self, video_id, tags):
        self.set_videos_tags([video_id], tags)

    def set_videos_tags(self, video_ids, tags):
        ids = list(dict.fromkeys(int(x) for x in video_ids))
        if not ids:
            return
        tags = clean_tags(tags)
        with self.db:
            for vid in ids:
                if self.db.execute('SELECT 1 FROM videos WHERE id=?', (vid,)).fetchone() is None:
                    raise ValueError('视频存档不存在。')
            self.db.executemany('DELETE FROM tags WHERE video_id=?', [(vid,) for vid in ids])
            if tags:
                self.db.executemany('INSERT INTO tags(video_id,tag) VALUES (?,?)', [(vid, t) for vid in ids for t in tags])
        self._search_index.upsert_videos(self.db, ids)

    def video_collection_ids(self, video_id):
        return [
            r[0] for r in self.db.execute(
                'SELECT collection_id FROM collection_items WHERE video_id=? ORDER BY collection_id',
                (int(video_id),),
            )
        ]

    def playback(self, video_id):
        row = self.db.execute('''SELECT p.* FROM playback p JOIN videos v ON v.id=p.video_id
            WHERE p.video_id=? AND p.size=v.size AND p.modified=v.modified
            AND p.relative_path=v.relative_path COLLATE NOCASE''', (video_id,)).fetchone()
        return dict(row) if row else None

    def playback_map(self, video_ids=None):
        """Return {video_id: {'position': float, 'duration': float, 'ratio': float}} for valid playback entries."""
        sql_base = '''SELECT p.video_id, p.position, p.duration
                      FROM playback p JOIN videos v ON v.id=p.video_id
                      WHERE p.size=v.size AND p.modified=v.modified
                        AND p.relative_path=v.relative_path COLLATE NOCASE
                        AND p.duration > 0 AND p.position > 0'''
        found = {}
        if video_ids is None:
            for vid, pos, dur in self.db.execute(sql_base):
                ratio = max(0.0, min(1.0, pos / dur)) if dur > 0 else 0.0
                found[vid] = {'position': pos, 'duration': dur, 'ratio': ratio}
            return found
        ids = list(dict.fromkeys(video_ids))
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ','.join('?' for _ in chunk)
            for vid, pos, dur in self.db.execute(sql_base + f' AND p.video_id IN ({marks})', chunk):
                ratio = max(0.0, min(1.0, pos / dur)) if dur > 0 else 0.0
                found[vid] = {'position': pos, 'duration': dur, 'ratio': ratio}
        return found

    _in_progress_cond = '''v.missing=0 AND p.size=v.size AND p.modified=v.modified
        AND p.relative_path=v.relative_path COLLATE NOCASE
        AND p.duration > 0 AND p.position > 0
        AND p.position < CASE WHEN p.duration > 10 THEN p.duration - 3 ELSE p.duration - 0.5 END'''

    def continue_watching_ids(self):
        rows = self.db.execute(f'''SELECT v.id
            FROM playback p
            CROSS JOIN videos v ON v.id=p.video_id
            LEFT JOIN video_opens vo ON vo.video_id=v.id
            WHERE {self._in_progress_cond}
            ORDER BY COALESCE(vo.opens, 0) DESC, (p.position / p.duration) DESC, v.id DESC''')
        return [r[0] for r in rows]

    def save_playback(self, video, position, duration):
        if not all(math.isfinite(v) and v >= 0 for v in (position, duration)):
            raise ValueError('播放进度无效。')
        current = self.db.execute('SELECT size,modified,relative_path FROM videos WHERE id=?', (video['id'],)).fetchone()
        if not current or (current[0], current[1], current[2].casefold()) != (video['size'], video['modified'], video['relative_path'].casefold()):
            return False
        with self.db:
            self.db.execute('''INSERT INTO playback VALUES(?,?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET
                position=excluded.position,duration=excluded.duration,size=excluded.size,
                modified=excluded.modified,relative_path=excluded.relative_path''',
                (video['id'], min(position, duration) if duration else position, duration, video['size'], video['modified'], video['relative_path']))
        return True

    def set_notes(self, video_id, notes):
        with self.db:
            self.db.execute('UPDATE videos SET notes=? WHERE id=?', (notes, video_id))
        self._search_index.upsert_videos(self.db, [video_id])

    def add_tags(self, video_ids, tags):
        ids = list(dict.fromkeys(int(x) for x in video_ids))
        tags = clean_tags(tags)
        with self.db:
            self.db.executemany('INSERT OR IGNORE INTO tags(video_id,tag) VALUES (?,?)', [(vid, t) for vid in ids for t in tags])
        self._search_index.upsert_videos(self.db, ids)

    def set_state(self, video_ids, state):
        if state not in STATES:
            raise ValueError('学习状态无效。')
        with self.db:
            self.db.executemany('UPDATE videos SET state=? WHERE id=?', [(state, vid) for vid in video_ids])

    def is_favorite(self, video_id):
        row = self.db.execute('SELECT 1+COALESCE(extra,0) FROM favorites LEFT JOIN video_like_bonus USING(video_id) WHERE video_id=?', (video_id,)).fetchone()
        return row[0] if row else 0

    def set_like_count(self, count, *, vid=None, folder=None):
        if type(count) is not int or not 0 <= count <= MAX_LIKE_COUNT:
            raise ValueError('喜欢次数必须是有效的非负整数。')
        if (vid is None) == (folder is None):
            raise ValueError('请选择一个视频或文件夹。')
        with self.db:
            if vid is not None:
                if self.db.execute('SELECT 1 FROM videos WHERE id=?', (vid,)).fetchone() is None:
                    raise ValueError('视频存档不存在。')
                if count:
                    self.db.execute('INSERT OR IGNORE INTO favorites VALUES (?)', (vid,))
                else:
                    self.db.execute('DELETE FROM favorites WHERE video_id=?', (vid,))
                self.db.execute('DELETE FROM video_like_bonus WHERE video_id=?', (vid,))
                if count > 1:
                    self.db.execute('INSERT INTO video_like_bonus VALUES (?,?)', (vid, count - 1))
            else:
                sid, path = folder
                path = normalize_relative(path)
                self.db.execute("""INSERT INTO folder_marks(source_id,path,favorite) VALUES (?,?,?)
                    ON CONFLICT(source_id,path) DO UPDATE SET favorite=excluded.favorite""", (sid, path, int(count > 0)))
                self.db.execute('DELETE FROM folder_like_bonus WHERE source_id=? AND path=?', (sid, path))
                if count > 1:
                    self.db.execute('INSERT INTO folder_like_bonus VALUES (?,?,?)', (sid, path, count - 1))

    def add_like(self, video_ids=(), folders=()):
        with self.db:
            for vid in video_ids:
                if self.db.execute('SELECT 1 FROM videos WHERE id=?', (vid,)).fetchone() is None:
                    raise ValueError('视频存档不存在。')
                if not self.db.execute('INSERT OR IGNORE INTO favorites VALUES (?)', (vid,)).rowcount:
                    cur = self.db.execute('SELECT extra FROM video_like_bonus WHERE video_id=?', (vid,)).fetchone()
                    if cur and cur[0] >= MAX_LIKE_COUNT - 1:
                        raise ValueError('喜欢次数已达上限。')
                    self.db.execute('INSERT INTO video_like_bonus VALUES (?,1) ON CONFLICT(video_id) DO UPDATE SET extra=extra+1', (vid,))
            for sid, path in folders:
                path = normalize_relative(path)
                changed = self.db.execute('''INSERT INTO folder_marks(source_id,path,favorite) VALUES (?,?,1)
                    ON CONFLICT(source_id,path) DO UPDATE SET favorite=1 WHERE favorite=0''', (sid, path)).rowcount
                if not changed:
                    cur = self.db.execute('SELECT extra FROM folder_like_bonus WHERE source_id=? AND path=?', (sid, path)).fetchone()
                    if cur and cur[0] >= MAX_LIKE_COUNT - 1:
                        raise ValueError('喜欢次数已达上限。')
                    self.db.execute('INSERT INTO folder_like_bonus VALUES (?,?,1) ON CONFLICT(source_id,path) DO UPDATE SET extra=extra+1', (sid, path))

    def set_favorite(self, video_ids, favorite):
        with self.db:
            sql = 'INSERT OR IGNORE INTO favorites(video_id) VALUES (?)' if favorite else 'DELETE FROM favorites WHERE video_id=?'
            self.db.executemany(sql, [(vid,) for vid in video_ids])

    def thumbnail(self, video_id):
        row = self.db.execute('''SELECT t.image FROM thumbnails t JOIN videos v ON v.id=t.video_id
            WHERE v.id=? AND t.size=v.size AND t.modified=v.modified
            AND t.relative_path=v.relative_path COLLATE NOCASE''', (video_id,)).fetchone()
        return row[0] if row else None

    def thumbnailed_video_ids(self, video_ids):
        ids = list(dict.fromkeys(video_ids))
        found = set()
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ','.join('?' for _ in chunk)
            rows = self.db.execute(
                f'''SELECT t.video_id FROM thumbnails t JOIN videos v ON v.id=t.video_id
                    WHERE v.id IN ({marks}) AND t.size=v.size AND t.modified=v.modified
                    AND t.relative_path=v.relative_path COLLATE NOCASE''',
                chunk,
            )
            found.update(r[0] for r in rows)
        return found

    def thumbnail_jobs(self, source_id=None, video_ids=None, force=False):
        if video_ids is not None:
            ids = list(dict.fromkeys(video_ids))
            if not ids:
                return []
            jobs = []
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                where, args = ['v.missing=0'], []
                if source_id is not None:
                    where.append('v.source_id=?')
                    args.append(source_id)
                where.append('v.id IN (' + ','.join('?' for _ in chunk) + ')')
                args.extend(chunk)
                if not force:
                    where.append('''NOT EXISTS(SELECT 1 FROM thumbnails t WHERE t.video_id=v.id
                        AND t.size=v.size AND t.modified=v.modified AND t.relative_path=v.relative_path COLLATE NOCASE)''')
                jobs.extend(dict(row) for row in self.db.execute(
                    '''SELECT v.id,v.name,v.relative_path,v.size,v.modified,s.root,COALESCE(m.duration,0) AS duration
                       FROM videos v JOIN sources s ON s.id=v.source_id''' + self._media_join
                    + ' WHERE ' + ' AND '.join(where) + ' ORDER BY v.id',
                    args,
                ))
            return sorted(jobs, key=lambda j: j['id'])
        where, args = ['v.missing=0'], []
        if source_id is not None:
            where.append('v.source_id=?')
            args.append(source_id)
        if not force:
            where.append('''NOT EXISTS(SELECT 1 FROM thumbnails t WHERE t.video_id=v.id
                AND t.size=v.size AND t.modified=v.modified AND t.relative_path=v.relative_path COLLATE NOCASE)''')
        return [dict(row) for row in self.db.execute(
            '''SELECT v.id,v.name,v.relative_path,v.size,v.modified,s.root,COALESCE(m.duration,0) AS duration
               FROM videos v JOIN sources s ON s.id=v.source_id''' + self._media_join
            + ' WHERE ' + ' AND '.join(where) + ' ORDER BY v.id',
            args,
        )]

    def set_thumbnail(self, job, image):
        validate_thumbnail(image)
        current = self.db.execute('SELECT size,modified,relative_path FROM videos WHERE id=?', (job['id'],)).fetchone()
        if current is None:
            raise ValueError('视频存档不存在。')
        if (current[0], current[1], current[2].casefold()) != (job['size'], job['modified'], job['relative_path'].casefold()):
            return False
        with self.db:
            self.db.execute('''INSERT INTO thumbnails VALUES (?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET
                image=excluded.image,size=excluded.size,modified=excluded.modified,relative_path=excluded.relative_path''',
                (job['id'], image, job['size'], job['modified'], current[2]))
        return True

    def set_thumbnails_batch(self, items):
        """Validate and upsert a batch of (job, image) thumbnails inside a single transaction."""
        pairs = list(items)
        if not pairs:
            return 0
        for _, image in pairs:
            validate_thumbnail(image)
        ids = list(dict.fromkeys(int(job['id']) for job, _ in pairs))
        current_map = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ','.join('?' for _ in chunk)
            for vid, size, mod, rel in self.db.execute(
                f'SELECT id,size,modified,relative_path FROM videos WHERE id IN ({marks})',
                chunk,
            ):
                current_map[vid] = (size, mod, rel)
        valid_by_id = {}
        for job, image in pairs:
            vid = int(job['id'])
            cur = current_map.get(vid)
            if cur is None:
                continue
            if (cur[0], cur[1], cur[2].casefold()) == (job['size'], job['modified'], job['relative_path'].casefold()):
                valid_by_id[vid] = (vid, image, job['size'], job['modified'], cur[2])
        if not valid_by_id:
            return 0
        with self.db:
            self.db.executemany(
                '''INSERT INTO thumbnails VALUES (?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET
                   image=excluded.image,size=excluded.size,modified=excluded.modified,relative_path=excluded.relative_path''',
                list(valid_by_id.values()),
            )
        return len(valid_by_id)

    def relink_video(self, video_id, relative, *, preserve_fingerprint=False):
        relative = normalize_relative(relative)
        row = self.db.execute('SELECT source_id FROM videos WHERE id=?', (video_id,)).fetchone()
        if row is None:
            raise ValueError('视频存档不存在。')
        sid = row[0]
        parts = relative.split('/')[:-1]
        parents = [(sid, '/'.join(parts[:i])) for i in range(1, len(parts) + 1)]
        with self.db:
            self.db.execute('UPDATE videos SET relative_path=?,name=?,missing=0 WHERE id=?', (relative, Path(relative).name, video_id))
            if preserve_fingerprint:
                self.db.execute('UPDATE thumbnails SET relative_path=? WHERE video_id=?', (relative, video_id))
                self.db.execute('UPDATE playback SET relative_path=? WHERE video_id=?', (relative, video_id))
            if parents:
                self.db.executemany(
                    'INSERT INTO directories(source_id,relative_path) VALUES (?,?) ON CONFLICT(source_id,relative_path) DO UPDATE SET missing=0',
                    parents,
                )
        self._search_index.upsert_videos(self.db, [video_id])

    def delete_videos(self, video_ids):
        ids = list(dict.fromkeys(int(x) for x in video_ids))
        with self.db:
            self.db.executemany('DELETE FROM videos WHERE id=?', [(vid,) for vid in ids])
        self._search_index.delete_videos(self.db, ids)

    def tags(self, source_id=None):
        if source_id is None:
            records = 'SELECT tag FROM tags UNION ALL SELECT tag FROM folder_tags'
            args = ()
        else:
            records = """SELECT t.tag FROM tags t JOIN videos v ON v.id=t.video_id WHERE v.source_id=?
                         UNION ALL SELECT tag FROM folder_tags WHERE source_id=?"""
            args = (source_id, source_id)
        query = f'SELECT tag,COUNT(*) FROM ({records}) GROUP BY tag COLLATE NOCASE ORDER BY tag COLLATE NOCASE'
        return [tuple(row) for row in self.db.execute(query, args)]

    def folder_metadata(self):
        meta = {}
        for sid, path, favorite, pinned in self.db.execute(
            '''SELECT f.source_id, f.path,
                      CASE WHEN f.favorite THEN 1 + COALESCE(b.extra, 0) ELSE 0 END,
                      f.pinned
               FROM folder_marks f LEFT JOIN folder_like_bonus b USING(source_id, path)'''
        ):
            meta[sid, path.casefold()] = dict(favorite=favorite, pinned=pinned)
        for sid, path, tag in self.db.execute('SELECT * FROM folder_tags ORDER BY tag'):
            meta.setdefault((sid, path.casefold()), {}).setdefault('tags', []).append(tag)
        for sid, path, opens in self.db.execute('SELECT * FROM folder_opens'):
            meta.setdefault((sid, path.casefold()), {})['opens'] = opens
        return meta

    def record_folder_open(self, sid, path):
        with self.db:
            self.db.execute('''INSERT INTO folder_opens VALUES (?,?,1) ON CONFLICT(source_id,path)
                DO UPDATE SET opens=opens+1''', (sid, normalize_relative(path)))

    def record_video_open(self, video_id):
        with self.db:
            self.db.execute('''INSERT INTO video_opens VALUES (?,1) ON CONFLICT(video_id)
                DO UPDATE SET opens=opens+1''', (video_id,))

    def mark_folders(self, folders, field, value):
        if field not in ('favorite', 'pinned'):
            raise ValueError('无效的文件夹标记。')
        normalized = [(sid, normalize_relative(path)) for sid, path in folders]
        with self.db:
            if field == 'favorite' and not value:
                self.db.executemany('DELETE FROM folder_like_bonus WHERE source_id=? AND path=?', normalized)
            self.db.executemany(f'''INSERT INTO folder_marks(source_id,path,{field}) VALUES (?,?,?)
                ON CONFLICT(source_id,path) DO UPDATE SET {field}=excluded.{field}''',
                [(sid, path, int(value)) for sid, path in normalized])

    def tag_folders(self, folders, tags, replace=False):
        tags = clean_tags(tags)
        with self.db:
            for sid, path in folders:
                path = normalize_relative(path)
                if replace:
                    self.db.execute('DELETE FROM folder_tags WHERE source_id=? AND path=?', (sid, path))
                self.db.executemany('INSERT OR IGNORE INTO folder_tags VALUES (?,?,?)',
                                    [(sid, path, tag) for tag in tags])

    def all_folders_by_source(self):
        """Return {source_id: [sorted folder paths]} across all sources in 2 queries total."""
        by_source = {}

        def include(sid, path):
            buckets = by_source.setdefault(sid, {})
            parent = ''
            for part in path.split('/'):
                candidate = parent + '/' + part if parent else part
                parent = buckets.setdefault(candidate.casefold(), candidate)

        for sid, rel in self.db.execute('SELECT source_id, relative_path FROM directories ORDER BY source_id, relative_path'):
            include(sid, rel)
        for sid, rel in self.db.execute('SELECT source_id, relative_path FROM videos'):
            if '/' in rel:
                include(sid, rel.rsplit('/', 1)[0])
        return {sid: sorted(b.values(), key=str.casefold) for sid, b in by_source.items()}

    def _collect_folders(self, source_id, *, active_only=False):
        folders = {}

        def include(path):
            parent = ''
            for part in path.split('/'):
                candidate = parent + '/' + part if parent else part
                parent = folders.setdefault(candidate.casefold(), candidate)

        missing_clause = ' AND missing=0' if active_only else ''
        for row in self.db.execute(
            f'SELECT relative_path FROM directories WHERE source_id=?{missing_clause} ORDER BY relative_path',
            (source_id,),
        ):
            include(row[0])
        for row in self.db.execute(
            f'SELECT relative_path FROM videos WHERE source_id=?{missing_clause}',
            (source_id,),
        ):
            if '/' in row[0]:
                include(row[0].rsplit('/', 1)[0])
        return sorted(folders.values(), key=str.casefold)

    def folders(self, source_id):
        return self._collect_folders(source_id, active_only=False)

    def active_folders(self, source_id):
        return self._collect_folders(source_id, active_only=True)

    _thumbnail_join = ''' LEFT JOIN thumbnails t ON t.video_id=v.id AND t.size=v.size
                          AND t.modified=v.modified AND t.relative_path=v.relative_path COLLATE NOCASE'''

    def navigation_covers(self):
        covers = {}
        query = '''SELECT v.source_id,v.relative_path,t.video_id
                   FROM thumbnails t
                   JOIN videos v ON v.id=t.video_id
                    AND t.size=v.size AND t.modified=v.modified
                    AND t.relative_path=v.relative_path COLLATE NOCASE
                   ORDER BY v.source_id,v.relative_path'''
        for sid, path, vid in self.db.execute(query):
            parent = path.rpartition('/')[0]
            while parent:
                covers.setdefault((sid, parent.casefold()), vid)
                parent = parent.rpartition('/')[0]
            covers.setdefault((sid, ''), vid)
        return covers

    def child_folders(self, source_id, folder=''):
        folder_norm = normalize_relative(folder) if folder else ''
        prefix_cf = [p.casefold() for p in folder_norm.split('/')] if folder_norm else []
        children = {}

        if folder_norm:
            p_start, p_end = _folder_bounds(folder_norm)
            dir_rows = self.db.execute(
                '''SELECT relative_path FROM directories
                   WHERE source_id=? AND relative_path>=? COLLATE NOCASE AND relative_path<? COLLATE NOCASE
                   ORDER BY relative_path''',
                (source_id, p_start, p_end),
            )
        else:
            dir_rows = self.db.execute(
                'SELECT relative_path FROM directories WHERE source_id=? ORDER BY relative_path',
                (source_id,),
            )

        for (path,) in dir_rows:
            rest = _strip_prefix_parts(path, prefix_cf)
            if rest:
                child_name = rest[0]
                key = child_name.casefold()
                if key not in children:
                    child_rel = f'{folder_norm}/{child_name}' if folder_norm else child_name
                    children[key] = {'name': child_name, 'relative_path': child_rel, 'video_count': 0, 'cover_ids': []}

        sql = 'SELECT v.relative_path,t.video_id FROM videos v' + self._thumbnail_join + ' WHERE v.source_id=?'
        args = [source_id]
        if folder_norm:
            p_start, p_end = _folder_bounds(folder_norm)
            sql += ' AND v.relative_path>=? COLLATE NOCASE AND v.relative_path<? COLLATE NOCASE'
            args.extend([p_start, p_end])
        sql += ' ORDER BY v.relative_path'
        for path, cover_id in self.db.execute(sql, args):
            rest = _strip_prefix_parts(path, prefix_cf)
            if rest and len(rest) >= 2:
                child_name = rest[0]
                key = child_name.casefold()
                child = children.get(key)
                if child is None:
                    child_rel = f'{folder_norm}/{child_name}' if folder_norm else child_name
                    child = children[key] = {'name': child_name, 'relative_path': child_rel, 'video_count': 0, 'cover_ids': []}
                child['video_count'] += 1
                if cover_id is not None and len(child['cover_ids']) < 4:
                    child['cover_ids'].append(cover_id)
        return sorted(children.values(), key=lambda item: item['name'].casefold())

    def collections(self):
        return [dict(row) for row in self.db.execute('''SELECT c.*,COUNT(ci.video_id) AS count
            FROM collections c LEFT JOIN collection_items ci ON ci.collection_id=c.id GROUP BY c.id ORDER BY c.id''')]

    def add_collection(self, name):
        with self.db:
            return self.db.execute('INSERT INTO collections(name) VALUES (?)', (required_name(name),)).lastrowid

    def rename_collection(self, collection_id, name):
        with self.db:
            self.db.execute('UPDATE collections SET name=? WHERE id=?', (required_name(name), collection_id))

    def delete_collection(self, collection_id):
        with self.db:
            self.db.execute('DELETE FROM collections WHERE id=?', (collection_id,))

    def add_to_collection(self, collection_id, video_ids):
        with self.db:
            position = self.db.execute('SELECT COALESCE(MAX(position),-1)+1 FROM collection_items WHERE collection_id=?', (collection_id,)).fetchone()[0]
            for vid in dict.fromkeys(video_ids):
                self.db.execute('INSERT OR IGNORE INTO collection_items VALUES (?,?,?)', (collection_id, vid, position))
                position += 1

    def remove_from_collection(self, collection_id, video_ids):
        with self.db:
            self.db.executemany('DELETE FROM collection_items WHERE collection_id=? AND video_id=?', [(collection_id, vid) for vid in video_ids])

    def move_in_collection(self, collection_id, video_id, direction):
        ids = [r[0] for r in self.db.execute('SELECT video_id FROM collection_items WHERE collection_id=? ORDER BY position,video_id', (collection_id,))]
        if video_id not in ids:
            return
        index = ids.index(video_id)
        target = index + direction
        if target < 0 or target >= len(ids):
            return
        ids[index], ids[target] = ids[target], ids[index]
        with self.db:
            self.db.executemany('UPDATE collection_items SET position=? WHERE collection_id=? AND video_id=?', [(i, collection_id, vid) for i, vid in enumerate(ids)])

    def reorder_collection(self, collection_id, ordered_video_ids):
        existing = [r[0] for r in self.db.execute('SELECT video_id FROM collection_items WHERE collection_id=? ORDER BY position,video_id', (collection_id,))]
        if not existing:
            return
        existing_set = set(existing)
        new_order = []
        seen = set()
        for raw in ordered_video_ids:
            vid = int(raw)
            if vid in existing_set and vid not in seen:
                new_order.append(vid)
                seen.add(vid)
        for vid in existing:
            if vid not in seen:
                new_order.append(vid)
        with self.db:
            self.db.executemany(
                'UPDATE collection_items SET position=? WHERE collection_id=? AND video_id=?',
                [(i, collection_id, vid) for i, vid in enumerate(new_order)],
            )

    def counts(self):
        y_start, y_end = _year_bounds(datetime.now().year)
        return dict(self.db.execute(f"""SELECT COUNT(*) AS total,
            (SELECT COUNT(*) FROM videos WHERE state='已学') AS learned,
            (SELECT COUNT(*) FROM videos WHERE state='在学') AS learning,
            (SELECT COUNT(*) FROM favorites) AS favorites,
            (SELECT COUNT(*) FROM milk_logs) AS milk_total,
            (SELECT COUNT(*) FROM milk_logs WHERE recorded_at>=? AND recorded_at<?) AS milk_year,
            (SELECT COUNT(*) FROM playback p CROSS JOIN videos v ON v.id=p.video_id WHERE {self._in_progress_cond}) AS continue_watching
            FROM videos""", (y_start, y_end)).fetchone())

    def add_milk_log(self, video_id, *, position=0.0, note='', recorded_at=None):
        video = self.video(video_id)
        try:
            pos = float(position or 0.0)
        except (TypeError, ValueError) as exc:
            raise ValueError('视频进度位置无效。') from exc
        if not math.isfinite(pos) or pos < 0:
            raise ValueError('视频进度位置不能为负数或非有限数。')
        clean_note = str(note or '').strip()
        if len(clean_note) > MAX_MILK_NOTE_LEN:
            raise ValueError(f'备注最多 {MAX_MILK_NOTE_LEN} 个字符。')
        stamp = normalize_recorded_at(recorded_at)
        with self.db:
            log_id = self.db.execute(
                '''INSERT INTO milk_logs(video_id, video_name, source_name, relative_path, recorded_at, position, note)
                   VALUES (?,?,?,?,?,?,?)''',
                (video['id'], video['name'], video['source_name'], video['relative_path'], stamp, pos, clean_note),
            ).lastrowid
        return {
            'id': log_id,
            'video_id': video['id'],
            'video_name': video['name'],
            'source_name': video['source_name'],
            'relative_path': video['relative_path'],
            'recorded_at': stamp,
            'date': stamp[:10],
            'time': stamp[11:19],
            'position': pos,
            'note': clean_note,
            'video_exists': True,
            'missing': video['missing'],
        }

    def update_milk_log(self, log_id, *, note=None, recorded_at=None):
        row = self.db.execute('SELECT note, recorded_at FROM milk_logs WHERE id=?', (int(log_id),)).fetchone()
        if row is None:
            raise ValueError('牛奶记录不存在。')
        new_note = row[0] if note is None else str(note).strip()
        if len(new_note) > MAX_MILK_NOTE_LEN:
            raise ValueError(f'备注最多 {MAX_MILK_NOTE_LEN} 个字符。')
        new_stamp = row[1] if recorded_at is None else normalize_recorded_at(recorded_at)
        with self.db:
            self.db.execute(
                'UPDATE milk_logs SET note=?, recorded_at=? WHERE id=?',
                (new_note, new_stamp, int(log_id)),
            )

    def delete_milk_log(self, log_id):
        with self.db:
            return self.db.execute('DELETE FROM milk_logs WHERE id=?', (int(log_id),)).rowcount > 0

    def milk_signature(self):
        row = self.db.execute(
            '''SELECT COUNT(*), COALESCE(MAX(id), 0),
                      COALESCE(SUM(length(note)), 0), COALESCE(MAX(recorded_at), '')
               FROM milk_logs'''
        ).fetchone()
        return (row[0], row[1], row[2], row[3])

    def milk_counts_map(self, video_ids=None, year=None):
        """Return {video_id: (year_count, total_count)} scoped to video_ids when provided."""
        y_start, y_end = _year_bounds(datetime.now().year if year is None else int(year))
        if video_ids is not None:
            ids = list(dict.fromkeys(int(x) for x in video_ids))
            if not ids:
                return {}
            found = {}
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                marks = ','.join('?' for _ in chunk)
                rows = self.db.execute(
                    f'''SELECT video_id,
                               COALESCE(SUM(CASE WHEN recorded_at>=? AND recorded_at<? THEN 1 ELSE 0 END), 0),
                               COUNT(*)
                        FROM milk_logs WHERE video_id IN ({marks}) GROUP BY video_id''',
                    [y_start, y_end, *chunk],
                )
                for vid, yc, tc in rows:
                    found[vid] = (yc, tc)
            return found
        rows = self.db.execute(
            '''SELECT video_id,
                      COALESCE(SUM(CASE WHEN recorded_at>=? AND recorded_at<? THEN 1 ELSE 0 END), 0),
                      COUNT(*)
               FROM milk_logs WHERE video_id IS NOT NULL GROUP BY video_id''',
            (y_start, y_end),
        )
        return {vid: (yc, tc) for vid, yc, tc in rows}

    def milk_daily_map(self, year=None):
        if year is not None:
            y_start, y_end = _year_bounds(year)
            rows = self.db.execute(
                '''SELECT substr(recorded_at,1,10), COUNT(*) FROM milk_logs
                   WHERE recorded_at>=? AND recorded_at<? GROUP BY 1''',
                (y_start, y_end),
            )
        else:
            rows = self.db.execute('SELECT substr(recorded_at,1,10), COUNT(*) FROM milk_logs GROUP BY 1')
        return {day: cnt for day, cnt in rows if day}

    def milk_years(self):
        rows = self.db.execute(
            'SELECT DISTINCT CAST(substr(recorded_at,1,4) AS INTEGER) AS y FROM milk_logs ORDER BY y DESC'
        ).fetchall()
        return [r[0] for r in rows if r[0]]

    def video_milk_counts(self, video_id, year=None):
        now = datetime.now()
        y_start, y_end = _year_bounds(now.year if year is None else int(year))
        d_start, d_end = _day_bounds(now.strftime('%Y-%m-%d'))
        row = self.db.execute(
            '''SELECT
                   COUNT(*) AS total,
                   COALESCE(SUM(CASE WHEN recorded_at>=? AND recorded_at<? THEN 1 ELSE 0 END), 0) AS year_count,
                   COALESCE(SUM(CASE WHEN recorded_at>=? AND recorded_at<=? THEN 1 ELSE 0 END), 0) AS today_count,
                   MAX(recorded_at) AS last_recorded_at
               FROM milk_logs WHERE video_id=?''',
            (y_start, y_end, d_start, d_end, int(video_id)),
        ).fetchone()
        return {
            'year': row['year_count'],
            'total': row['total'],
            'today': row['today_count'],
            'last_recorded_at': row['last_recorded_at'],
        }

    def milk_summary(self, year=None, *, include_top=True):
        now = datetime.now()
        d_start, d_end = _day_bounds(now.strftime('%Y-%m-%d'))
        m_start, m_end = _month_bounds(now.year, now.month)
        if year is None:
            where, args = '', ()
        else:
            where = ' WHERE recorded_at>=? AND recorded_at<?'
            args = _year_bounds(year)
        row = self.db.execute(
            f'''SELECT
                    COUNT(*) AS total,
                    COUNT(DISTINCT substr(recorded_at,1,10)) AS days,
                    COUNT(DISTINCT CASE WHEN video_id IS NOT NULL THEN 'id:' || video_id
                        ELSE 'snap:' || source_name || char(0) || relative_path || char(0) || video_name END) AS videos,
                    COALESCE(SUM(CASE WHEN recorded_at>=? AND recorded_at<=? THEN 1 ELSE 0 END), 0) AS today_cnt,
                    COALESCE(SUM(CASE WHEN recorded_at>=? AND recorded_at<? THEN 1 ELSE 0 END), 0) AS this_month_cnt
                FROM milk_logs{where}''',
            (d_start, d_end, m_start, m_end, *args),
        ).fetchone()
        monthly = [0] * 12
        for m_str, cnt in self.db.execute(
            f'SELECT substr(recorded_at,6,2) AS m, COUNT(*) FROM milk_logs{where} GROUP BY m',
            args,
        ):
            if m_str and m_str.isdigit():
                idx = int(m_str) - 1
                if 0 <= idx < 12:
                    monthly[idx] = cnt
        if year is None or int(year) == now.year:
            today_count = row['today_cnt']
            this_month_count = row['this_month_cnt']
        else:
            today_count = 0
            this_month_count = 0
        top_video = None
        if include_top:
            stats = self.milk_video_stats(year=year)
            top_video = stats[0] if stats else None
        return {
            'year': None if year is None else int(year),
            'total': row['total'],
            'days': row['days'],
            'videos': row['videos'],
            'today': today_count,
            'this_month': this_month_count,
            'monthly': monthly,
            'top_video': top_video,
        }

    def milk_timeline(self, year=None, *, month=None, date=None, video_id=None, snapshot_key=None, query=''):
        where, args = [], []
        if date:
            d_start, d_end = _day_bounds(date)
            where.append('m.recorded_at>=? AND m.recorded_at<=?')
            args.extend([d_start, d_end])
        elif year is not None and month is not None:
            m_start, m_end = _month_bounds(year, month)
            where.append('m.recorded_at>=? AND m.recorded_at<?')
            args.extend([m_start, m_end])
        else:
            if year is not None:
                y_start, y_end = _year_bounds(year)
                where.append('m.recorded_at>=? AND m.recorded_at<?')
                args.extend([y_start, y_end])
            if month is not None:
                where.append('substr(m.recorded_at,6,2)=?')
                args.append(f'{int(month):02d}')
        if video_id is not None:
            where.append('m.video_id=?')
            args.append(int(video_id))
        elif snapshot_key is not None:
            snap_name, snap_src, snap_rel = snapshot_key
            where.append('m.video_id IS NULL AND m.video_name=? AND m.source_name=? AND m.relative_path=?')
            args.extend([snap_name, snap_src, snap_rel])
        sql = '''SELECT m.id, m.video_id,
                        COALESCE(v.name, m.video_name) AS video_name,
                        COALESCE(s.name, m.source_name) AS source_name,
                        COALESCE(v.relative_path, m.relative_path) AS relative_path,
                        m.recorded_at, m.position, m.note,
                        CASE WHEN v.id IS NOT NULL THEN 1 ELSE 0 END AS video_exists,
                        COALESCE(v.missing, 1) AS missing
                 FROM milk_logs m
                 LEFT JOIN videos v ON v.id=m.video_id
                 LEFT JOIN sources s ON s.id=v.source_id'''
        if where:
            sql += ' WHERE ' + ' AND '.join(where)
        sql += ' ORDER BY m.recorded_at DESC, m.id DESC'
        needle = query.strip().casefold()
        result = []
        for r in self.db.execute(sql, args):
            item = dict(r)
            item['video_exists'] = bool(item['video_exists'])
            stamp = item['recorded_at']
            item['date'] = stamp[:10]
            item['time'] = stamp[11:19]
            if needle:
                hay = f"{item['video_name']}\n{item['source_name']}\n{item['relative_path']}\n{item['note']}\n{stamp}".casefold()
                if needle not in hay:
                    continue
            result.append(item)
        return result

    def milk_video_stats(self, year=None, *, month=None, query='', sort='count'):
        year_str = None if year is None else f'{int(year):04d}'
        month_str = None if month is None else f'{int(month):02d}'
        cond = '(? IS NULL OR substr(m.recorded_at,1,4)=?) AND (? IS NULL OR substr(m.recorded_at,6,2)=?)'
        c_args = (year_str, year_str, month_str, month_str)
        sql = f'''SELECT
                    m.video_id,
                    COALESCE(v.name, m.video_name) AS video_name,
                    COALESCE(s.name, m.source_name) AS source_name,
                    COALESCE(v.relative_path, m.relative_path) AS relative_path,
                    CASE WHEN v.id IS NOT NULL THEN 1 ELSE 0 END AS video_exists,
                    COALESCE(v.missing, 1) AS missing,
                    CASE WHEN m.video_id IS NOT NULL THEN 'id:' || m.video_id
                         ELSE 'snap:' || m.source_name || char(0) || m.relative_path || char(0) || m.video_name
                    END AS group_key,
                    COUNT(*) AS total_count,
                    SUM(CASE WHEN {cond} THEN 1 ELSE 0 END) AS year_count,
                    COUNT(DISTINCT CASE WHEN {cond} THEN substr(m.recorded_at,1,10) END) AS days_count,
                    MAX(CASE WHEN {cond} THEN m.recorded_at END) AS last_recorded_at,
                    MIN(CASE WHEN {cond} THEN m.recorded_at END) AS first_recorded_at
                FROM milk_logs m
                LEFT JOIN videos v ON v.id=m.video_id
                LEFT JOIN sources s ON s.id=v.source_id
                GROUP BY group_key
                HAVING year_count > 0'''
        needle = query.strip().casefold()
        rows = []
        for r in self.db.execute(sql, c_args * 4):
            item = dict(r)
            item.pop('group_key', None)
            item['video_exists'] = bool(item['video_exists'])
            if needle:
                hay = f"{item['video_name']}\n{item['source_name']}\n{item['relative_path']}".casefold()
                if needle not in hay:
                    continue
            rows.append(item)
        # Stable multi-pass sort for exact descending string + numeric tie-breaking.
        rows.sort(key=lambda x: x['video_name'].casefold())
        rows.sort(key=lambda x: x['last_recorded_at'] or '', reverse=True)
        if sort == 'recent':
            return rows
        if sort == 'total':
            rows.sort(key=lambda x: (x['total_count'], x['year_count']), reverse=True)
        else:
            rows.sort(key=lambda x: (x['year_count'], x['total_count']), reverse=True)
        return rows
