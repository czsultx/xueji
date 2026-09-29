"""Path validation without probing source disks during normal browsing."""
from pathlib import Path, PureWindowsPath


def normalize_relative(value):
    value = str(value).replace('\\', '/')
    p = PureWindowsPath(value)
    parts = value.split('/')
    if (not value or p.is_absolute() or p.drive or p.root
            or any(part in ('', '.', '..') for part in parts)
            or any(c in value for c in ':\x00<>"|?*')
            or any(part.endswith((' ', '.')) for part in parts)):
        raise ValueError('视频路径必须是资料源内的有效相对路径。')
    return '/'.join(parts)


def normalize_root(value):
    value = str(value).strip()
    if not value or not Path(value).is_absolute():
        raise ValueError('资料源根目录必须是绝对路径，例如 E:\\学习资料。')
    # absolute() is lexical: do not resolve() or access removable media here.
    return str(Path(value).absolute())


def resolve_video(root, relative):
    """Only call on an explicit open/relink action, never to render the catalog."""
    relative = normalize_relative(relative)
    base = Path(root).resolve()
    target = (base / relative).resolve()
    if not target.is_relative_to(base):
        raise ValueError('文件路径超出了资料源根目录。')
    return target
