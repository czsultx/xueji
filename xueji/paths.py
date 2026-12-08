"""Path validation without probing source disks during normal browsing."""
import os
from pathlib import Path, PureWindowsPath
import stat

_RESERVED_DEVICE_NAMES = frozenset({
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
})


def _is_reserved_segment(part):
    stem = part.split('.', 1)[0].rstrip(' ').upper()
    return stem in _RESERVED_DEVICE_NAMES


def normalize_relative(value):
    value = str(value).replace('\\', '/')
    p = PureWindowsPath(value)
    parts = value.split('/')
    if (not value or p.is_absolute() or p.drive or p.root
            or any(part in ('', '.', '..') for part in parts)
            or any(ord(c) < 32 or c in ':<>"|?*' for c in value)
            or any(part.endswith((' ', '.')) or _is_reserved_segment(part) for part in parts)):
        raise ValueError('视频路径必须是资料源内的有效相对路径。')
    return '/'.join(parts)


def normalize_root(value):
    value = str(value).strip()
    if not value or any(ord(c) < 32 for c in value) or not Path(value).is_absolute():
        raise ValueError('资料源根目录必须是绝对路径，例如 E:\\学习资料。')
    # abspath() is purely lexical: normalizes '..' without probing removable media.
    return os.path.abspath(value)


def is_reparse_point(path):
    """Return True if path itself is a symlink, Windows junction, or other reparse point."""
    target = Path(path)
    if target.is_symlink():
        return True
    if hasattr(target, 'is_junction') and target.is_junction():
        return True
    try:
        info = target.lstat()
    except OSError:
        return False
    return bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def has_reparse_component(root, relative):
    """Check whether any path component under root is a symlink/junction without banning subst roots."""
    current = Path(root)
    for part in normalize_relative(relative).split('/'):
        current = current / part
        if is_reparse_point(current):
            return True
    return False


def resolve_video(root, relative):
    """Only call on an explicit open/relink action, never to render the catalog."""
    relative = normalize_relative(relative)
    base = Path(root).resolve()
    target = (base / relative).resolve()
    if not target.is_relative_to(base):
        raise ValueError('文件路径超出了资料源根目录。')
    return target
