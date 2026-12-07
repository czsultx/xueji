"""SQLite catalog. All browsing is independent of source disk availability."""
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3

from .paths import normalize_relative, normalize_root
from .thumbnails import validate_png
from .video_config import VideoConfigs, validate_config

STATES = ('未学', '在学', '已学')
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
CREATE INDEX IF NOT EXISTS idx_video_source ON videos(source_id);
CREATE TABLE IF NOT EXISTS playback (
 video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
 position REAL NOT NULL, duration REAL NOT NULL,
 size INTEGER NOT NULL, modified REAL NOT NULL, relative_path TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_tag ON tags(tag);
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
PRAGMA user_version=10;
"""
TABLES = ('sources', 'videos', 'tags', 'collections', 'collection_items', 'favorites', 'directories', 'thumbnails', 'playback', 'video_configs', 'folder_marks', 'folder_tags', 'video_opens', 'folder_opens', 'media_info', 'video_like_bonus', 'folder_like_bonus')
VERSION_TABLES = {1: TABLES[:5], 2: TABLES[:6], 3: TABLES[:7], 4: TABLES[:8], 5: TABLES[:9], 6: TABLES[:10], 7: TABLES[:12], 8: TABLES[:14], 9: TABLES[:15], 10: TABLES}


def clean_tags(tags):
    found = {}
    for tag in tags:
        tag = str(tag).strip()
        if tag:
            if len(tag) > 80:
                raise ValueError('每个标签最多 80 个字符。')
            found.setdefault(tag.casefold(), tag)
    return list(found.values())


def required_name(name):
    name = name.strip()
    if not name:
        raise ValueError('名称不能为空。')
    return name


class Store(VideoConfigs):
    def __init__(self, path):
        self.path = Path(path).absolute()
        if self.path.suffix.lower() not in ('.sqlite3', '.xueji'):
            raise ValueError('资料库只能使用 .sqlite3 或 .xueji 文件，不能写入视频文件。')
        if self.path.exists():
            with self.path.open('rb') as existing:
                if existing.read(16) != b'SQLite format 3\x00':
                    raise ValueError('该位置已存在非资料库文件，已拒绝覆盖。请更换数据目录。')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('PRAGMA busy_timeout=5000')
        try:
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.execute('PRAGMA synchronous=NORMAL')
        except sqlite3.OperationalError:
            pass
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if version and version not in VERSION_TABLES:
            self.db.close()
            raise ValueError('数据库版本不受支持，请使用创建该存档的软件版本。')
        self.db.executescript(SCHEMA)

    def close(self):
        try:
            self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        except sqlite3.Error:
            pass
        self.db.close()

    def add_source(self, name, root):
        with self.db:
            return self.db.execute('INSERT INTO sources(name,root) VALUES (?,?)',
                                   (required_name(name), normalize_root(root))).lastrowid

    def update_source(self, source_id, name, root):
        with self.db:
            self.db.execute('UPDATE sources SET name=?,root=? WHERE id=?',
                            (required_name(name), normalize_root(root), source_id))

    def sources(self):
        return [dict(row) for row in self.db.execute('''SELECT s.*, COUNT(v.id) AS count
             FROM sources s LEFT JOIN videos v ON v.source_id=s.id GROUP BY s.id ORDER BY s.id''')]

    def source(self, source_id):
        row = self.db.execute('SELECT * FROM sources WHERE id=?', (source_id,)).fetchone()
        if row is None:
            raise ValueError('资料源不存在。')
        return dict(row)

    def delete_source(self, source_id):
        with self.db:
            self.db.execute('DELETE FROM sources WHERE id=?', (source_id,))

    def apply_scan(self, source_id, entries):
        self.source(source_id)
        validated = [(source_id, normalize_relative(e.relative_path),
                      Path(e.relative_path.replace('\\', '/')).name, e.size, e.modified) for e in entries]
        folder_paths = set(normalize_relative(folder) for folder in getattr(entries, 'folders', ()))
        for _, relative, *_ in validated:
            parts = relative.split('/')[:-1]
            folder_paths.update('/'.join(parts[:i]) for i in range(1, len(parts)+1))
        with self.db:
            old_count = self.db.execute('SELECT COUNT(*) FROM videos WHERE source_id=?', (source_id,)).fetchone()[0]
            self.db.execute('UPDATE videos SET missing=1 WHERE source_id=?', (source_id,))
            self.db.executemany('''INSERT INTO videos(source_id,relative_path,name,size,modified)
                VALUES (?,?,?,?,?) ON CONFLICT(source_id,relative_path) DO UPDATE SET
                name=excluded.name,size=excluded.size,modified=excluded.modified,missing=0''', validated)
            self.db.execute('UPDATE directories SET missing=1 WHERE source_id=?', (source_id,))
            self.db.executemany('''INSERT INTO directories(source_id,relative_path) VALUES (?,?)
                ON CONFLICT(source_id,relative_path) DO UPDATE SET missing=0''', [(source_id, path) for path in folder_paths])
            self.cache_media_info(source_id, entries)
            self.db.execute('UPDATE sources SET last_scan=? WHERE id=?',
                            (datetime.now().isoformat(timespec='seconds'), source_id))
            total, missing = self.db.execute('SELECT COUNT(*),COALESCE(SUM(missing),0) FROM videos WHERE source_id=?', (source_id,)).fetchone()
        return {'found': len(entries), 'new': total-old_count, 'missing': missing}

    _media_join = ' LEFT JOIN media_info m ON m.video_id=v.id AND m.size=v.size AND m.modified=v.modified'

    def cache_media_info(self, sid, entries):
        self.db.executemany('''INSERT OR REPLACE INTO media_info
            SELECT id,size,modified,?,?,? FROM videos WHERE source_id=? AND relative_path=? AND size=? AND modified=?''',
            [(e.duration,e.width,e.height,sid,e.relative_path,e.size,e.modified) for e in entries
             if getattr(e,'duration',0) or getattr(e,'width',0)])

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
        folder_cf = folder.casefold()
        count = 0
        for (rel,) in self.db.execute(sql, args):
            if source_id is not None and rel.rpartition('/')[0].casefold() != folder_cf:
                continue
            count += 1
        return count

    def videos(self, query='', source_id=None, folder=None, collection_id=None, tag=None, state=None, favorite=False, recursive=True):
        cover_column = 't.video_id AS cover_id,' if favorite else ''
        sql = f'''SELECT v.*,m.duration,m.width,m.height,COALESCE((SELECT opens FROM video_opens WHERE video_id=v.id),0) AS opens,{cover_column}s.name AS source_name,s.root,
                 COALESCE((SELECT 1+COALESCE(b.extra,0) FROM favorites f LEFT JOIN video_like_bonus b USING(video_id) WHERE f.video_id=v.id),0) AS favorite,
                 (SELECT json_group_array(tag) FROM tags WHERE video_id=v.id) AS tags_json
                 FROM videos v JOIN sources s ON s.id=v.source_id''' + self._media_join
        if favorite:
            sql += self._thumbnail_join
        where, args = [], []
        if favorite:
            where.append('EXISTS(SELECT 1 FROM favorites f WHERE f.video_id=v.id)')
        if collection_id is not None:
            sql += ' JOIN collection_items ci ON ci.video_id=v.id'
            where.append('ci.collection_id=?')
            args.append(collection_id)
        if source_id is not None:
            where.append('v.source_id=?')
            args.append(source_id)
        if folder:
            folder = normalize_relative(folder) + '/'
            where.append('substr(v.relative_path,1,?)=? COLLATE NOCASE')
            args.extend([len(folder), folder])
        if not recursive:
            where.append("instr(substr(v.relative_path,?),'/')=0")
            args.append(len(folder)+1 if folder else 1)
        if tag:
            where.append('EXISTS (SELECT 1 FROM tags t WHERE t.video_id=v.id AND t.tag=? COLLATE NOCASE)')
            args.append(tag)
        if state in STATES:
            where.append('v.state=?')
            args.append(state)
        if query.strip():
            needle = '%' + query.strip().replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
            where.append("""(v.name LIKE ? ESCAPE '!' OR v.relative_path LIKE ? ESCAPE '!'
              OR v.notes LIKE ? ESCAPE '!' OR EXISTS
              (SELECT 1 FROM tags t WHERE t.video_id=v.id AND t.tag LIKE ? ESCAPE '!'))""")
            args.extend([needle] * 4)
        if where:
            sql += ' WHERE ' + ' AND '.join(where)
        sql += ' ORDER BY ' + ('ci.position,v.id' if collection_id is not None else 'v.name COLLATE NOCASE,v.id')
        rows = []
        for row in self.db.execute(sql, args):
            item = dict(row)
            item['tags'] = json.loads(item.pop('tags_json'))
            rows.append(item)
        return rows

    def video(self, video_id):
        row = self.db.execute('SELECT v.*,m.duration,m.width,m.height,s.root,s.name AS source_name FROM videos v JOIN sources s ON v.source_id=s.id' + self._media_join + ' WHERE v.id=?', (video_id,)).fetchone()
        if row is None:
            raise ValueError('视频存档不存在。')
        result = dict(row)
        count = self.db.execute('SELECT opens FROM video_opens WHERE video_id=?',(video_id,)).fetchone()
        result['opens'] = count[0] if count else 0
        result['favorite'] = self.is_favorite(video_id)
        result['tags'] = [r[0] for r in self.db.execute('SELECT tag FROM tags WHERE video_id=? ORDER BY rowid', (video_id,))]
        return result

    def edit_video(self, video_id, tags, notes, state):
        if state not in STATES:
            raise ValueError('学习状态无效。')
        tags = clean_tags(tags)
        with self.db:
            self.db.execute('UPDATE videos SET notes=?,state=? WHERE id=?', (notes, state, video_id))
            self.db.execute('DELETE FROM tags WHERE video_id=?', (video_id,))
            self.db.executemany('INSERT INTO tags(video_id,tag) VALUES (?,?)', [(video_id, t) for t in tags])

    def playback(self, video_id):
        row = self.db.execute('''SELECT p.* FROM playback p JOIN videos v ON v.id=p.video_id
            WHERE p.video_id=? AND p.size=v.size AND p.modified=v.modified
            AND p.relative_path=v.relative_path COLLATE NOCASE''', (video_id,)).fetchone()
        return dict(row) if row else None

    def save_playback(self, video, position, duration):
        if not all(math.isfinite(v) and v >= 0 for v in (position,duration)):
            raise ValueError('播放进度无效。')
        current = self.db.execute('SELECT size,modified,relative_path FROM videos WHERE id=?', (video['id'],)).fetchone()
        if not current or (current[0],current[1],current[2].casefold()) != (video['size'],video['modified'],video['relative_path'].casefold()):
            return False
        with self.db:
            self.db.execute('''INSERT INTO playback VALUES(?,?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET
                position=excluded.position,duration=excluded.duration,size=excluded.size,
                modified=excluded.modified,relative_path=excluded.relative_path''',
                (video['id'],min(position,duration) if duration else position,duration,video['size'],video['modified'],video['relative_path']))
        return True

    def set_notes(self, video_id, notes):
        with self.db:
            self.db.execute('UPDATE videos SET notes=? WHERE id=?', (notes, video_id))

    def add_tags(self, video_ids, tags):
        tags = clean_tags(tags)
        with self.db:
            self.db.executemany('INSERT OR IGNORE INTO tags(video_id,tag) VALUES (?,?)', [(vid, t) for vid in video_ids for t in tags])

    def set_state(self, video_ids, state):
        if state not in STATES:
            raise ValueError('学习状态无效。')
        with self.db:
            self.db.executemany('UPDATE videos SET state=? WHERE id=?', [(state, vid) for vid in video_ids])

    def is_favorite(self, video_id):
        row=self.db.execute('SELECT 1+COALESCE(extra,0) FROM favorites LEFT JOIN video_like_bonus USING(video_id) WHERE video_id=?',(video_id,)).fetchone()
        return row[0] if row else 0

    def set_like_count(self,count,*,vid=None,folder=None):
        if type(count) is not int or not 0 <= count <= 2**63-1:
            raise ValueError('喜欢次数必须是有效的非负整数。')
        if (vid is None) == (folder is None):
            raise ValueError('请选择一个视频或文件夹。')
        with self.db:
            if vid is not None:
                if count:
                    self.db.execute('INSERT OR IGNORE INTO favorites VALUES (?)',(vid,))
                else:
                    self.db.execute('DELETE FROM favorites WHERE video_id=?',(vid,))
                self.db.execute('DELETE FROM video_like_bonus WHERE video_id=?',(vid,))
                if count>1:
                    self.db.execute('INSERT INTO video_like_bonus VALUES (?,?)',(vid,count-1))
            else:
                sid,path=folder
                path=normalize_relative(path)
                self.db.execute("""INSERT INTO folder_marks(source_id,path,favorite) VALUES (?,?,?)
                    ON CONFLICT(source_id,path) DO UPDATE SET favorite=excluded.favorite""",(sid,path,int(count>0)))
                self.db.execute('DELETE FROM folder_like_bonus WHERE source_id=? AND path=?',(sid,path))
                if count>1:
                    self.db.execute('INSERT INTO folder_like_bonus VALUES (?,?,?)',(sid,path,count-1))

    def add_like(self, video_ids=(), folders=()):
        with self.db:
            for vid in video_ids:
                if not self.db.execute('INSERT OR IGNORE INTO favorites VALUES (?)',(vid,)).rowcount:
                    self.db.execute('INSERT INTO video_like_bonus VALUES (?,1) ON CONFLICT(video_id) DO UPDATE SET extra=extra+1',(vid,))
            for sid,path in folders:
                path=normalize_relative(path)
                changed=self.db.execute('''INSERT INTO folder_marks(source_id,path,favorite) VALUES (?,?,1)
                    ON CONFLICT(source_id,path) DO UPDATE SET favorite=1 WHERE favorite=0''',(sid,path)).rowcount
                if not changed:
                    self.db.execute('INSERT INTO folder_like_bonus VALUES (?,?,1) ON CONFLICT(source_id,path) DO UPDATE SET extra=extra+1',(sid,path))

    def set_favorite(self, video_ids, favorite):
        with self.db:
            sql = 'INSERT OR IGNORE INTO favorites(video_id) VALUES (?)' if favorite else 'DELETE FROM favorites WHERE video_id=?'
            self.db.executemany(sql, [(vid,) for vid in video_ids])

    def thumbnail(self, video_id):
        row = self.db.execute('''SELECT t.image FROM thumbnails t JOIN videos v ON v.id=t.video_id
            WHERE v.id=? AND t.size=v.size AND t.modified=v.modified
            AND t.relative_path=v.relative_path COLLATE NOCASE''', (video_id,)).fetchone()
        return row[0] if row else None

    def thumbnail_jobs(self, source_id=None, video_ids=None, force=False):
        where, args = ['v.missing=0'], []
        if source_id is not None:
            where.append('v.source_id=?')
            args.append(source_id)
        if video_ids is not None:
            if not video_ids:
                return []
            where.append('v.id IN (' + ','.join('?' for _ in video_ids) + ')')
            args.extend(video_ids)
        if not force:
            where.append('''NOT EXISTS(SELECT 1 FROM thumbnails t WHERE t.video_id=v.id
                AND t.size=v.size AND t.modified=v.modified AND t.relative_path=v.relative_path COLLATE NOCASE)''')
        return [dict(row) for row in self.db.execute('''SELECT v.id,v.name,v.relative_path,v.size,v.modified,s.root
            FROM videos v JOIN sources s ON s.id=v.source_id WHERE ''' + ' AND '.join(where) + ' ORDER BY v.id', args)]

    def set_thumbnail(self, job, image):
        validate_png(image)
        video = self.video(job['id'])
        if (video['size'], video['modified'], video['relative_path'].casefold()) != (job['size'], job['modified'], job['relative_path'].casefold()):
            return False
        with self.db:
            self.db.execute('''INSERT INTO thumbnails VALUES (?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET
                image=excluded.image,size=excluded.size,modified=excluded.modified,relative_path=excluded.relative_path''',
                (job['id'], image, job['size'], job['modified'], job['relative_path']))
        return True

    def relink_video(self, video_id, relative):
        relative = normalize_relative(relative)
        with self.db:
            self.db.execute('UPDATE videos SET relative_path=?,name=?,missing=0 WHERE id=?', (relative, Path(relative).name, video_id))

    def delete_videos(self, video_ids):
        with self.db:
            self.db.executemany('DELETE FROM videos WHERE id=?', [(vid,) for vid in video_ids])

    def tags(self, source_id=None):
        if source_id is None:
            records = 'SELECT tag FROM tags UNION ALL SELECT tag FROM folder_tags'
            args = ()
        else:
            records = """SELECT t.tag FROM tags t JOIN videos v ON v.id=t.video_id WHERE v.source_id=?
                         UNION ALL SELECT tag FROM folder_tags WHERE source_id=?"""
            args = (source_id,source_id)
        query = f'SELECT tag,COUNT(*) FROM ({records}) GROUP BY tag COLLATE NOCASE ORDER BY tag COLLATE NOCASE'
        return [tuple(row) for row in self.db.execute(query,args)]

    def folder_metadata(self):
        meta = {}
        for sid, path, favorite, pinned in self.db.execute('SELECT f.source_id,f.path,f.favorite+COALESCE(b.extra,0),f.pinned FROM folder_marks f LEFT JOIN folder_like_bonus b USING(source_id,path)'):
            meta[sid, path.casefold()] = dict(favorite=favorite, pinned=pinned)
        for sid, path, tag in self.db.execute('SELECT * FROM folder_tags ORDER BY tag'):
            meta.setdefault((sid, path.casefold()), {}).setdefault('tags', []).append(tag)
        for sid,path,opens in self.db.execute('SELECT * FROM folder_opens'):
            meta.setdefault((sid,path.casefold()), {})['opens'] = opens
        return meta

    def record_folder_open(self, sid, path):
        with self.db:
            self.db.execute('''INSERT INTO folder_opens VALUES (?,?,1) ON CONFLICT(source_id,path)
                DO UPDATE SET opens=opens+1''', (sid,normalize_relative(path)))

    def record_video_open(self, video_id):
        with self.db:
            self.db.execute('''INSERT INTO video_opens VALUES (?,1) ON CONFLICT(video_id)
                DO UPDATE SET opens=opens+1''', (video_id,))

    def mark_folders(self, folders, field, value):
        if field not in ('favorite', 'pinned'):
            raise ValueError('无效的文件夹标记。')
        with self.db:
            if field=='favorite' and not value:
                self.db.executemany('DELETE FROM folder_like_bonus WHERE source_id=? AND path=?',folders)
            self.db.executemany(f'''INSERT INTO folder_marks(source_id,path,{field}) VALUES (?,?,?)
                ON CONFLICT(source_id,path) DO UPDATE SET {field}=excluded.{field}''',
                [(sid, normalize_relative(path), int(value)) for sid, path in folders])

    def tag_folders(self, folders, tags, replace=False):
        tags = clean_tags(tags)
        with self.db:
            for sid, path in folders:
                path = normalize_relative(path)
                if replace:
                    self.db.execute('DELETE FROM folder_tags WHERE source_id=? AND path=?', (sid,path))
                self.db.executemany('INSERT OR IGNORE INTO folder_tags VALUES (?,?,?)',
                                    [(sid,path,tag) for tag in tags])

    def folders(self, source_id):
        folders = {}

        def include(path):
            parent = ''
            for part in path.split('/'):
                candidate = parent + '/' + part if parent else part
                parent = folders.setdefault(candidate.casefold(), candidate)

        for row in self.db.execute('SELECT relative_path FROM directories WHERE source_id=? ORDER BY relative_path', (source_id,)):
            include(row[0])
        for row in self.db.execute('SELECT relative_path FROM videos WHERE source_id=?', (source_id,)):
            if '/' in row[0]:
                include(row[0].rsplit('/', 1)[0])
        return sorted(folders.values(), key=str.casefold)

    _thumbnail_join = ''' LEFT JOIN thumbnails t ON t.video_id=v.id AND t.size=v.size
                          AND t.modified=v.modified AND t.relative_path=v.relative_path COLLATE NOCASE'''

    def navigation_covers(self):
        covers = {}
        query = 'SELECT v.source_id,v.relative_path,t.video_id FROM videos v' + self._thumbnail_join
        for sid,path,vid in self.db.execute(query+' WHERE t.video_id IS NOT NULL ORDER BY v.source_id,v.relative_path'):
            parent = path.rpartition('/')[0]
            while parent:
                covers.setdefault((sid,parent.casefold()),vid)
                parent = parent.rpartition('/')[0]
            covers.setdefault((sid,''),vid)
        return covers

    def child_folders(self, source_id, folder=''):
        prefix = normalize_relative(folder) + '/' if folder else ''
        children = {}
        for path in self.folders(source_id):
            if not path.casefold().startswith(prefix.casefold()):
                continue
            remainder = path[len(prefix):]
            if remainder and '/' not in remainder:
                children[remainder.casefold()] = {'name': remainder, 'relative_path': path, 'video_count': 0, 'cover_ids': []}
        sql = 'SELECT v.relative_path,t.video_id FROM videos v' + self._thumbnail_join
        for path, cover_id in self.db.execute(sql + ' WHERE v.source_id=? ORDER BY v.relative_path', (source_id,)):
            if path.casefold().startswith(prefix.casefold()):
                remainder = path[len(prefix):]
                if '/' in remainder:
                    key = remainder.split('/', 1)[0].casefold()
                    if key in children:
                        child = children[key]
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

    def counts(self):
        return dict(self.db.execute("""SELECT COUNT(*) AS total,COALESCE(SUM(state='已学'),0) AS learned,
            COALESCE(SUM(state='在学'),0) AS learning,
            (SELECT COUNT(*) FROM favorites) AS favorites FROM videos""").fetchone())

    def is_source_location(self, destination):
        destination = Path(destination).absolute()
        resolved = destination.resolve()
        for source in self.sources():
            root = Path(source['root']).absolute()
            if destination.is_relative_to(root) or resolved.is_relative_to(root.resolve()):
                return True
        return False

    def backup(self, destination):
        destination = Path(destination).absolute()
        if destination.suffix.lower() != '.xueji':
            raise ValueError('备份只能保存为新的 .xueji 文件，不能使用视频文件名。')
        if self.is_source_location(destination):
            raise ValueError('资料源目录只读。请将备份保存到所有资料源目录之外。')
        if destination.exists() or destination.is_symlink():
            raise ValueError('为保护原有文件，备份不覆盖任何已存在的文件。请选择新的文件名。')
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation protects even an unregistered or hard-linked file.
        # Keep the reservation handle open during backup (no delete sharing on Windows).
        with destination.open('xb'):
            target = sqlite3.connect(destination)
            try:
                self.db.backup(target)
            finally:
                target.close()

    def restore(self, source):
        source = Path(source).absolute()
        if source == self.path:
            raise ValueError('请选择导出的备份文件，而不是当前数据库。')
        incoming = None
        try:
            incoming = sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)
            incoming.execute('PRAGMA trusted_schema=OFF')
            if incoming.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('备份数据库损坏。')
            version = incoming.execute('PRAGMA user_version').fetchone()[0]
            if version not in VERSION_TABLES:
                raise ValueError('备份版本不受支持。')
            backup_tables = VERSION_TABLES[version]
            objects = incoming.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND type IN ('table','view','trigger')").fetchall()
            if set(objects) != {('table', t) for t in backup_tables}:
                raise ValueError('这不是有效的学迹备份。')
            for table in backup_tables:
                expected = [r[1] for r in self.db.execute(f'PRAGMA table_info({table})')]
                actual = [r[1] for r in incoming.execute(f'PRAGMA table_info({table})')]
                if actual != expected:
                    raise ValueError('备份的数据结构不兼容。')
            if incoming.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('备份包含失效的关联。')
            # Copy values into our schema; never execute schema/SQL from the backup.
            data = {t: incoming.execute(f'SELECT * FROM {t}').fetchall() if t in backup_tables else [] for t in TABLES}
            self._validate_backup_values(data)
            before = self.path.parent / ('before-restore-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.xueji')
            if self.is_source_location(before):
                before = source.parent / before.name
            self.backup(before)
            with self.db:
                for table in reversed(TABLES):
                    self.db.execute(f'DELETE FROM {table}')
                for table in TABLES:
                    if data[table]:
                        marks = ','.join('?' for _ in data[table][0])
                        self.db.executemany(f'INSERT INTO {table} VALUES ({marks})', data[table])
            return before
        except (sqlite3.Error, TypeError, AttributeError) as exc:
            raise ValueError('无法恢复：备份无效、损坏或数据不兼容。当前存档保持不变。') from exc
        finally:
            if incoming is not None:
                incoming.close()

    def _validate_backup_values(self, data):
        for table, rows in data.items():
            columns = self.db.execute(f'PRAGMA table_info({table})').fetchall()
            for row in rows:
                for column, value in zip(columns, row):
                    name, kind = column[1], column[2]
                    if value is None and table == 'sources' and name == 'last_scan':
                        continue
                    valid = ((kind == 'TEXT' and isinstance(value, str))
                             or (kind == 'BLOB' and isinstance(value, bytes))
                             or (kind == 'INTEGER' and type(value) is int)
                             or (kind == 'REAL' and type(value) in (int, float) and math.isfinite(value)))
                    if not valid:
                        raise ValueError(f'备份字段类型不正确：{table}.{name}。当前存档保持不变。')
                record = dict(zip((c[1] for c in columns), row))
                if table in ('sources', 'collections'):
                    required_name(record['name'])
                if table == 'sources':
                    normalize_root(record['root'])
                elif table == 'videos':
                    if normalize_relative(record['relative_path']) != record['relative_path']:
                        raise ValueError('备份包含未规范化的视频路径。')
                    if record['state'] not in STATES or record['missing'] not in (0, 1) or record['size'] < 0:
                        raise ValueError('备份中的视频状态或文件大小无效。')
                elif table in ('folder_marks', 'folder_tags', 'folder_opens', 'folder_like_bonus'):
                    if normalize_relative(record['path']) != record['path']:
                        raise ValueError('文件夹路径无效。')
                    if table == 'folder_tags' and clean_tags([record['tag']]) != [record['tag']]:
                        raise ValueError('文件夹标签无效。')
                elif table == 'tags':
                    if clean_tags([record['tag']]) != [record['tag']]:
                        raise ValueError('备份中的标签无效。')
                elif table == 'collection_items' and record['position'] < 0:
                    raise ValueError('备份中的专题顺序无效。')
                elif table == 'directories':
                    if normalize_relative(record['relative_path']) != record['relative_path'] or record['missing'] not in (0, 1):
                        raise ValueError('备份中的目录路径或状态无效。')
                elif table == 'thumbnails':
                    validate_png(record['image'])
                    normalize_relative(record['relative_path'])
                    if record['size'] < 0:
                        raise ValueError('备份中的缩略图指纹无效。')
                elif table == 'playback':
                    normalize_relative(record['relative_path'])
                    if record['position'] < 0 or record['duration'] < 0 or record['size'] < 0:
                        raise ValueError('备份中的播放记录无效。')
                elif table == 'video_configs':
                    validate_config(record['config_id'],record['document'])
