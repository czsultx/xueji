"""Per-video JSON configuration copies, with the catalog as recovery authority."""
import json
import math
import os
from pathlib import Path
import re
import tempfile
import uuid

from .paths import is_reparse_point


def validate_config(config_id, document):
    if not isinstance(config_id, str) or not re.fullmatch(r'[0-9a-f]{32}', config_id):
        raise ValueError('视频配置编号无效。')
    try:
        data = json.loads(document)
        if type(data.get('version')) is not int or data['version'] != 1 or data['config_id'] != config_id:
            raise ValueError('视频配置版本或编号无效。')
        markers = data['markers']
        if not isinstance(markers, list) or len(markers) > 5000:
            raise ValueError('每个视频最多保存 5000 个片段标记。')
        for marker in markers:
            value, title = marker['time'], marker['title']
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError('标记时间必须是有效的非负秒数。')
            if not isinstance(title, str) or not title.strip() or len(title) > 1000:
                raise ValueError('标记名称不能为空，最多 1000 字。')
        return markers
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        raise ValueError('视频配置格式无效。') from exc


class VideoConfigs:
    def _config_path(self, config_id):
        if not isinstance(config_id, str) or not re.fullmatch(r'[0-9a-f]{32}', config_id):
            raise ValueError('视频配置编号无效。')
        path = self.path.parent / 'video-configs' / self.path.stem / (config_id + '.json')
        if self.is_source_location(path):
            raise ValueError('配置目录位于资料源内，已拒绝写入。请将资料库放在本机独立目录。')
        # A redirected directory must not turn a local configuration write into a source write.
        for part in (path, path.parent, path.parent.parent):
            if is_reparse_point(part):
                raise ValueError('配置路径不能使用链接或目录联接。')
        return path

    def _write_config(self, config_id, document):
        path = self._config_path(config_id)
        encoded = document.encode('utf-8')
        if path.is_file():
            try:
                if path.read_bytes() == encoded:
                    return path
            except OSError:
                pass
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent,
                                             prefix='.config-', suffix='.tmp', delete=False) as output:
                temporary = Path(output.name)
                output.write(encoded)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        return path

    def marker_config_path(self, video_id):
        row = self.db.execute('SELECT config_id,document FROM video_configs WHERE video_id=?', (video_id,)).fetchone()
        if row is None:
            return None
        return self._write_config(row['config_id'], row['document'])

    def markers(self, video_id):
        row = self.db.execute('SELECT config_id,document FROM video_configs WHERE video_id=?', (video_id,)).fetchone()
        if row is None:
            return []
        return validate_config(row['config_id'], row['document'])

    def save_markers(self, video_id, markers):
        video = self.video(video_id)
        row = self.db.execute('SELECT config_id FROM video_configs WHERE video_id=?', (video_id,)).fetchone()
        config_id = row['config_id'] if row else uuid.uuid4().hex
        data = {'version': 1, 'config_id': config_id, 'video': video['relative_path'],
                'source': video['source_name'], 'markers': markers}
        document = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=True)
        validated = validate_config(config_id, document)
        data['markers'] = sorted(validated, key=lambda m: m['time'])
        document = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
        self._config_path(config_id)  # Protect source directories before committing anything.
        with self.db:
            self.db.execute('''INSERT INTO video_configs VALUES(?,?,?) ON CONFLICT(video_id)
                DO UPDATE SET document=excluded.document''', (video_id, config_id, document))
        try:
            return self._write_config(config_id, document)
        except OSError as exc:
            raise OSError('标记已存入资料库，但独立配置文件写入失败；可点击“查看配置”重试。') from exc
