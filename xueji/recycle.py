"""Remove only the confirmed catalog entry and optionally recycle its matching media file."""
import os
import stat
from pathlib import Path

from .paths import has_reparse_component, resolve_video


def remove_candidate(store, candidate, recycle):
    video = store.video(candidate.video_id)
    path = Path(video['root']) / video['relative_path']
    if (os.path.normcase(str(path)), video['size'], video['modified']) != (
        os.path.normcase(str(candidate.path)), candidate.size, candidate.modified
    ):
        raise ValueError('存档已变化，请重新查重。')
    if recycle:
        from send2trash.win.modern import send2trash
        if has_reparse_component(video['root'], video['relative_path']):
            raise ValueError('文件已移动、已离线或路径已重定向。')
        target = resolve_video(video['root'], video['relative_path'])
        if not target.is_file():
            raise ValueError('文件已移动、已离线或路径已重定向。')
        info = target.lstat()
        if (not stat.S_ISREG(info.st_mode)
                or (getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))
                or (info.st_size, info.st_mtime) != (candidate.size, candidate.modified)):
            raise ValueError('磁盘文件已变化，请更新目录后再试。')
        send2trash(str(target))
        if target.exists():
            raise OSError('系统未能将文件移入回收站。')
    store.delete_videos([candidate.video_id])
