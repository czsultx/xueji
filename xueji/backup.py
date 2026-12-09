"""Offline backup, streaming restore, and read-only source location guards."""
from datetime import datetime
import math
import os
from pathlib import Path
import sqlite3

from .paths import normalize_relative, normalize_root
from .subtitle_codec import validate_subtitle_blob
from .thumbnails import validate_png
from .video_config import validate_config

_BATCH_SIZE = 500


class BackupMixin:
    """Mixin for Store providing source-location containment checks and safe backup/restore."""

    def is_source_location(self, destination):
        dest_abs = Path(os.path.normcase(os.path.abspath(destination)))
        dest_res = Path(os.path.normcase(str(Path(destination).resolve())))
        for (raw_root,) in self.db.execute('SELECT root FROM sources'):
            root_abs = Path(os.path.normcase(os.path.abspath(raw_root)))
            if dest_abs.is_relative_to(root_abs) or dest_res.is_relative_to(root_abs):
                return True
            # Only resolve roots on the same drive as destination so offline external disks are never probed.
            if root_abs.drive == dest_res.drive:
                try:
                    root_res = Path(os.path.normcase(str(Path(raw_root).resolve())))
                    if dest_res.is_relative_to(root_res):
                        return True
                except OSError:
                    pass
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
        completed = False
        # Exclusive creation protects even an unregistered or hard-linked file.
        # Keep the reservation handle open during backup (no delete sharing on Windows).
        try:
            with destination.open('xb'):
                target = sqlite3.connect(destination)
                try:
                    self.db.backup(target)
                    completed = True
                finally:
                    target.close()
        finally:
            if not completed:
                try:
                    destination.unlink(missing_ok=True)
                except OSError:
                    pass

    def restore(self, source):
        from .store import TABLES, VERSION_TABLES
        source = Path(source).absolute()
        try:
            same_file = source == self.path or source.resolve() == self.path.resolve()
        except OSError:
            same_file = source == self.path
        if same_file:
            raise ValueError('请选择导出的备份文件，而不是当前数据库。')
        incoming = None
        try:
            uri = source.as_uri() + '?mode=ro'
            try:
                incoming = sqlite3.connect(uri, uri=True)
                incoming.execute('PRAGMA trusted_schema=OFF')
                quick = incoming.execute('PRAGMA quick_check').fetchone()[0]
            except sqlite3.Error:
                if incoming is not None:
                    try:
                        incoming.close()
                    except sqlite3.Error:
                        pass
                    incoming = None
                incoming = sqlite3.connect(uri + '&immutable=1', uri=True)
                incoming.execute('PRAGMA trusted_schema=OFF')
                quick = incoming.execute('PRAGMA quick_check').fetchone()[0]
            if quick != 'ok':
                raise ValueError('备份数据库损坏。')
            version = incoming.execute('PRAGMA user_version').fetchone()[0]
            if version not in VERSION_TABLES:
                raise ValueError('备份版本不受支持。')
            backup_tables = VERSION_TABLES[version]
            objects = incoming.execute(
                "SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND type IN ('table','view','trigger')"
            ).fetchall()
            if set(objects) != {('table', t) for t in backup_tables}:
                raise ValueError('这不是有效的学迹备份。')
            table_columns = {}
            for table in backup_tables:
                cols = self.db.execute(f'PRAGMA table_info({table})').fetchall()
                expected = [r[1] for r in cols]
                actual = [r[1] for r in incoming.execute(f'PRAGMA table_info({table})')]
                if actual != expected:
                    raise ValueError('备份的数据结构不兼容。')
                table_columns[table] = cols
            if incoming.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('备份包含失效的关联。')
            # Stream-validate every row in batches before creating pre-restore copy or mutating self.db.
            for table in backup_tables:
                cols = table_columns[table]
                cursor = incoming.execute(f'SELECT * FROM {table}')
                while True:
                    batch = cursor.fetchmany(_BATCH_SIZE)
                    if not batch:
                        break
                    for row in batch:
                        self._validate_backup_row(table, cols, row)
            before = self.path.parent / ('before-restore-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.xueji')
            if self.is_source_location(before):
                before = source.parent / before.name
            self.backup(before)
            try:
                with self.db:
                    for table in reversed(TABLES):
                        self.db.execute(f'DELETE FROM {table}')
                    for table in backup_tables:
                        cols = table_columns[table]
                        marks = ','.join('?' for _ in cols)
                        insert_sql = f'INSERT INTO {table} VALUES ({marks})'
                        cursor = incoming.execute(f'SELECT * FROM {table}')
                        while True:
                            batch = cursor.fetchmany(_BATCH_SIZE)
                            if not batch:
                                break
                            self.db.executemany(insert_sql, batch)
            except Exception:
                try:
                    before.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            return before
        except (sqlite3.Error, TypeError, AttributeError) as exc:
            raise ValueError('无法恢复：备份无效、损坏或数据不兼容。当前存档保持不变。') from exc
        finally:
            if incoming is not None:
                incoming.close()

    def _validate_backup_row(self, table, columns, row):
        from .store import MAX_MILK_NOTE_LEN, STATES, clean_tags, normalize_recorded_at, required_name
        for column, value in zip(columns, row):
            name, kind = column[1], column[2]
            if value is None and ((table == 'sources' and name == 'last_scan')
                                  or (table == 'milk_logs' and name == 'video_id')):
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
            if not record['name'].strip() or any(sep in record['name'] for sep in ('/', '\\', '\x00')):
                raise ValueError('备份中的视频名称无效。')
            if record['state'] not in STATES or record['missing'] not in (0, 1) or record['size'] < 0:
                raise ValueError('备份中的视频状态或文件大小无效。')
        elif table in ('folder_marks', 'folder_tags', 'folder_opens', 'folder_like_bonus'):
            if normalize_relative(record['path']) != record['path']:
                raise ValueError('文件夹路径无效。')
            if table == 'folder_marks' and (record['favorite'] not in (0, 1) or record['pinned'] not in (0, 1)):
                raise ValueError('文件夹标记无效。')
            if table == 'folder_tags' and clean_tags([record['tag']]) != [record['tag']]:
                raise ValueError('文件夹标签无效。')
            if table == 'folder_opens' and record['opens'] < 0:
                raise ValueError('文件夹打开次数无效。')
            if table == 'folder_like_bonus' and record['extra'] <= 0:
                raise ValueError('文件夹喜欢加成无效。')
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
            if normalize_relative(record['relative_path']) != record['relative_path'] or record['size'] < 0:
                raise ValueError('备份中的缩略图指纹无效。')
        elif table == 'playback':
            if (normalize_relative(record['relative_path']) != record['relative_path']
                    or record['position'] < 0 or record['duration'] < 0 or record['size'] < 0):
                raise ValueError('备份中的播放记录无效。')
        elif table == 'video_configs':
            validate_config(record['config_id'], record['document'])
        elif table == 'video_opens' and record['opens'] < 0:
            raise ValueError('备份中的打开次数无效。')
        elif table == 'video_like_bonus' and record['extra'] <= 0:
            raise ValueError('备份中的喜欢加成无效。')
        elif table == 'media_info':
            if record['size'] < 0 or record['duration'] < 0 or record['width'] < 0 or record['height'] < 0:
                raise ValueError('备份中的媒体信息无效。')
        elif table == 'milk_logs':
            if not record['video_name'].strip() or any(sep in record['video_name'] for sep in ('/', '\\', '\x00')):
                raise ValueError('备份中的牛奶记录视频名称无效。')
            if record['relative_path'] and normalize_relative(record['relative_path']) != record['relative_path']:
                raise ValueError('备份中的牛奶记录路径无效。')
            normalize_recorded_at(record['recorded_at'])
            if record['position'] < 0 or len(record['note']) > MAX_MILK_NOTE_LEN:
                raise ValueError('备份中的牛奶记录进度或备注无效。')
        elif table == 'subtitles':
            if not record['source_lang'].strip() or len(record['source_lang']) > 32:
                raise ValueError('备份中的字幕源语言无效。')
            if not record['target_lang'].strip() or len(record['target_lang']) > 32:
                raise ValueError('备份中的字幕目标语言无效。')
            if normalize_relative(record['relative_path']) != record['relative_path'] or record['size'] < 0:
                raise ValueError('备份中的字幕指纹无效。')
            if record['complete'] not in (0, 1):
                raise ValueError('备份中的字幕完成状态无效。')
            normalize_recorded_at(record['updated_at'])
            validate_subtitle_blob(record['payload'])
