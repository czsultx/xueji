"""Atomic, thread-safe and cross-process-safe UI preferences storage (ui-prefs.json)."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time

_PREFS_LOCK = threading.Lock()


def prefs_path(db_path):
    return Path(db_path).parent / 'ui-prefs.json'


def safe_int(value, default):
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def load_prefs(db_path):
    path = prefs_path(db_path)
    for attempt in range(3):
        try:
            raw = path.read_text(encoding='utf-8')
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            if attempt < 2:
                time.sleep(0.02 * (attempt + 1))
    return {}


def _atomic_write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(prefix='.ui-prefs-', suffix='.tmp', dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        for attempt in range(5):
            try:
                os.replace(tmp_path, path)
                return True
            except PermissionError:
                if attempt < 4:
                    time.sleep(0.02 * (attempt + 1))
                else:
                    raise
    except OSError:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def save_prefs(store, updates):
    path = prefs_path(store.path)
    if store.is_source_location(path):
        return {}
    with _PREFS_LOCK:
        current = load_prefs(store.path)
        if not isinstance(updates, dict) or not updates:
            return current
        changed = False
        for key, value in updates.items():
            if current.get(key) != value:
                current[key] = value
                changed = True
        if changed:
            _atomic_write_json(path, current)
        return current


def record_recent_played(store, video_id, *, max_items=100):
    vid = int(video_id)
    path = prefs_path(store.path)
    if store.is_source_location(path):
        return []
    with _PREFS_LOCK:
        current = load_prefs(store.path)
        recent = [
            int(x) for x in current.get('recent_played', [])
            if (isinstance(x, int) and not isinstance(x, bool))
            or (isinstance(x, str) and x.isdigit())
        ]
        if recent and recent[0] == vid:
            return recent
        updated = [vid] + [x for x in recent if x != vid][:max(0, max_items - 1)]
        current['recent_played'] = updated
        _atomic_write_json(path, current)
        return updated
