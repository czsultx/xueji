"""Safe disk + catalog move engine for relocating or merging a registered source."""
from dataclasses import replace
from datetime import datetime
import errno
import os
from pathlib import Path
import shutil
import stat
import time

from .file_ops import _existing_catalog_paths
from .paths import has_reparse_component, is_reparse_point, normalize_relative
from .scanner import scan

_COPY_CHUNK_SIZE = 2 * 1024 * 1024


class MoveCancelled(Exception):
    pass


def fmt_bytes(n):
    value = float(max(0, int(n or 0)))
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if value < 1024 or unit == 'TB':
            if unit == 'B':
                return f'{int(value)} B'
            if unit in ('GB', 'TB'):
                return f'{value:.2f} {unit}'
            return f'{value:.1f} {unit}'
        value /= 1024.0
    return '0 B'


def _is_same_volume(path_a, path_b):
    try:
        return Path(path_a).stat().st_dev == Path(path_b).stat().st_dev
    except OSError:
        return False


def _force_rmtree(root_dir):
    """Remove a directory tree best-effort, clearing Windows read-only attributes."""
    root_p = Path(root_dir)
    if not os.path.lexists(root_p):
        return []
    errors = []
    for dirpath, dirnames, filenames in os.walk(root_p, topdown=False, followlinks=False):
        for fname in filenames:
            fp = Path(dirpath) / fname
            try:
                fp.unlink()
            except PermissionError:
                try:
                    os.chmod(fp, stat.S_IWRITE)
                    fp.unlink()
                except OSError as exc:
                    errors.append(str(fp))
                    _ = exc
            except OSError:
                errors.append(str(fp))
        for dname in dirnames:
            dp = Path(dirpath) / dname
            try:
                dp.rmdir()
            except PermissionError:
                try:
                    os.chmod(dp, stat.S_IWRITE)
                    dp.rmdir()
                except OSError:
                    errors.append(str(dp))
            except OSError:
                errors.append(str(dp))
    try:
        root_p.rmdir()
    except PermissionError:
        try:
            os.chmod(root_p, stat.S_IWRITE)
            root_p.rmdir()
        except OSError:
            errors.append(str(root_p))
    except OSError:
        errors.append(str(root_p))
    return errors


def _cleanup_old_source(source_root):
    return _force_rmtree(source_root)


def _inspect_tree(source_root, cancelled=None):
    """Walk source_root without following symlinks; return (dir_rels, file_items, total_bytes)."""
    root_p = Path(source_root)
    dir_rels = []
    file_items = []
    total_bytes = 0
    pending = [(str(root_p), '')]
    reparse_flag = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)

    while pending:
        if cancelled and cancelled():
            raise MoveCancelled('已取消移动，原目录和存档均未修改。')
        directory, rel_prefix = pending.pop()
        try:
            scanner = os.scandir(directory)
        except OSError as exc:
            raise OSError(f'无法读取原资料源目录，请检查权限：{directory}') from exc
        with scanner as entries:
            for entry in entries:
                if cancelled and cancelled():
                    raise MoveCancelled('已取消移动，原目录和存档均未修改。')
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    raise OSError(f'无法访问文件，请检查权限或占用：{entry.path}') from exc
                if entry.is_symlink() or (getattr(info, 'st_file_attributes', 0) & reparse_flag):
                    raise ValueError('原资料源内包含符号链接或目录联接，为保护原盘数据，请先手动处理后再移动。')
                rel = f'{rel_prefix}/{entry.name}' if rel_prefix else entry.name
                if entry.is_dir(follow_symlinks=False):
                    dir_rels.append(rel)
                    pending.append((entry.path, rel))
                elif entry.is_file(follow_symlinks=False):
                    size = int(info.st_size)
                    file_items.append((Path(entry.path), rel, size))
                    total_bytes += size
                else:
                    raise ValueError(f'遇到不支持的特殊文件系统对象：{entry.path}')
    dir_rels.sort(key=lambda r: (r.count('/'), r.casefold()))
    return dir_rels, file_items, total_bytes


def plan_source_move(store, source_id, dest_parent, folder_name=None):
    """Validate and preview moving a registered source to dest_parent/folder_name."""
    source = store.source(int(source_id))
    video_count = int(store.db.execute(
        'SELECT COUNT(*) FROM videos WHERE source_id=?', (source['id'],)
    ).fetchone()[0])

    base_plan = {
        'ok': False,
        'error': '',
        'conflict': False,
        'suggested_name': '',
        'mode': 'relocate',
        'source_id': source['id'],
        'source_name': source['name'],
        'source_root': source['root'],
        'video_count': video_count,
        'target_source_id': None,
        'target_source_name': '',
        'target_source_root': '',
        'dest_parent': str(dest_parent or '').strip(),
        'folder_name': '' if folder_name is None else str(folder_name).strip(),
        'target_dir': '',
        'dest_prefix': '',
        'same_volume': False,
        'file_count': 0,
        'dir_count': 0,
        'total_bytes': 0,
        'free_bytes': 0,
    }

    def fail(msg, *, conflict=False, suggested_name=''):
        base_plan['ok'] = False
        base_plan['error'] = msg
        base_plan['conflict'] = conflict
        base_plan['suggested_name'] = suggested_name
        return base_plan

    source_raw = Path(source['root'])
    if is_reparse_point(source_raw):
        return fail('原资料源根目录是符号链接或目录联接，不支持直接移动。')
    if not source_raw.is_dir():
        return fail('原资料源目录不可用，请接入硬盘并确认根目录存在。')
    try:
        source_root = source_raw.resolve(strict=True)
    except OSError:
        return fail('原资料源目录不可用，请确认权限和硬盘连接。')

    base_plan['source_root'] = str(source_root)
    if not base_plan['folder_name']:
        base_plan['folder_name'] = source_root.name

    if source_root == source_root.parent:
        return fail('不能移动整个磁盘分区根目录。')

    db_file = store.path.resolve()
    db_dir = store.path.parent.resolve()
    if db_file.is_relative_to(source_root) or db_dir.is_relative_to(source_root):
        return fail('原资料源包含学迹数据库所在目录，无法移动。')

    dest_text = str(dest_parent or '').strip()
    if not dest_text:
        return fail('请选择目标父目录。')
    dest_p = Path(dest_text)
    if not dest_p.is_absolute():
        return fail('目标父目录必须是绝对路径。')
    if is_reparse_point(dest_p):
        return fail('目标父目录是符号链接或目录联接，不支持移入。')
    if not dest_p.is_dir():
        return fail('目标父目录不存在或暂不可用，请确认目录已连接。')
    try:
        dest_parent_res = dest_p.resolve(strict=True)
    except OSError:
        return fail('无法访问目标父目录，请检查权限。')
    base_plan['dest_parent'] = str(dest_parent_res)

    raw_name = source_root.name if folder_name is None or not str(folder_name).strip() else str(folder_name).strip()
    if '/' in raw_name or '\\' in raw_name:
        return fail('目标文件夹名称不能包含路径分隔符。')
    try:
        norm_name = normalize_relative(raw_name)
    except ValueError:
        return fail('目标文件夹名称无效，不能包含特殊字符或保留设备名。')
    if '/' in norm_name:
        return fail('目标文件夹名称必须是单级目录名。')
    base_plan['folder_name'] = norm_name

    target_dir = dest_parent_res / norm_name
    base_plan['target_dir'] = str(target_dir)

    if os.path.normcase(str(target_dir)) == os.path.normcase(str(source_root)):
        return fail('目标路径与当前资料源位置相同，无需移动。')
    if dest_parent_res.is_relative_to(source_root) or target_dir.is_relative_to(source_root):
        return fail('不能将资料源移动到自身或其子目录内部。')
    if db_dir.is_relative_to(target_dir) or target_dir.is_relative_to(db_dir) or db_file.is_relative_to(target_dir):
        return fail('目标路径不能与学迹数据库所在目录重叠。')

    other_sources = [s for s in store.sources() if s['id'] != source['id']]
    source_abs = Path(os.path.normcase(os.path.abspath(source_root)))
    target_abs = Path(os.path.normcase(os.path.abspath(target_dir)))
    other_info = []
    matching_targets = []

    for s in other_sources:
        other_raw = Path(s['root'])
        other_abs = Path(os.path.normcase(os.path.abspath(other_raw)))
        other_res = None
        if other_abs.drive == source_abs.drive or other_abs.drive == target_abs.drive:
            try:
                if other_raw.is_dir():
                    other_res = other_raw.resolve()
            except OSError:
                other_res = None
        other_info.append((s, other_abs, other_res))

        if other_abs.is_relative_to(source_abs) or (other_res is not None and other_res.is_relative_to(source_root)):
            return fail(f'原资料源内部还嵌套注册了子资料源「{s["name"]}」，为避免断链，请先单独处理子资料源。')
        if (other_abs != target_abs and other_abs.is_relative_to(target_abs)) or (
            other_res is not None and other_res != target_dir and other_res.is_relative_to(target_dir)
        ):
            return fail(f'目标路径「{target_dir}」已包含其他资料源「{s["name"]}」，请更换目标目录或文件夹名。')
        if other_res is not None and dest_parent_res.is_relative_to(other_res):
            matching_targets.append((len(other_res.parts), s, other_res))

    rel_parent = ''
    existing_target_paths = set()
    if matching_targets:
        matching_targets.sort(key=lambda item: item[0], reverse=True)
        _, target_src, target_src_res = matching_targets[0]
        base_plan['mode'] = 'merge'
        base_plan['target_source_id'] = target_src['id']
        base_plan['target_source_name'] = target_src['name']
        base_plan['target_source_root'] = target_src['root']
        if dest_parent_res != target_src_res:
            rel_parent = normalize_relative(dest_parent_res.relative_to(target_src_res).as_posix())
            if has_reparse_component(target_src_res, rel_parent):
                return fail('目标资料源到目标父目录之间包含符号链接或目录联接，无法移入。')
            base_plan['dest_prefix'] = f'{rel_parent}/{norm_name}'
        else:
            base_plan['dest_prefix'] = norm_name
        existing_target_paths = _existing_catalog_paths(store, target_src['id'])
    else:
        base_plan['mode'] = 'relocate'

    def _collides(cand_name):
        cand_dir = dest_parent_res / cand_name
        if os.path.lexists(cand_dir):
            return True
        cand_abs = Path(os.path.normcase(os.path.abspath(cand_dir)))
        if db_dir.is_relative_to(cand_dir) or cand_dir.is_relative_to(db_dir):
            return True
        for _, other_abs, other_res in other_info:
            if other_abs == cand_abs or other_abs.is_relative_to(cand_abs):
                return True
            if other_res is not None and (other_res == cand_dir or other_res.is_relative_to(cand_dir)):
                return True
        if base_plan['mode'] == 'merge':
            cand_prefix = f'{rel_parent}/{cand_name}' if rel_parent else cand_name
            if cand_prefix.casefold() in existing_target_paths:
                return True
        return False

    if _collides(norm_name):
        idx = 1
        while _collides(f'{norm_name} - 副本 ({idx})'):
            idx += 1
        suggested = f'{norm_name} - 副本 ({idx})'
        return fail(
            f'目标位置已存在同名目录或存档「{norm_name}」，请修改文件夹名称或采用建议名称。',
            conflict=True,
            suggested_name=suggested,
        )

    try:
        dir_rels, file_items, total_bytes = _inspect_tree(source_root)
    except (ValueError, OSError) as exc:
        return fail(str(exc))

    same_volume = _is_same_volume(source_root, dest_parent_res)
    try:
        free_bytes = int(shutil.disk_usage(dest_parent_res).free)
    except OSError as exc:
        return fail(f'无法获取目标磁盘可用空间：{exc}')

    base_plan['same_volume'] = same_volume
    base_plan['file_count'] = len(file_items)
    base_plan['dir_count'] = len(dir_rels)
    base_plan['total_bytes'] = total_bytes
    base_plan['free_bytes'] = free_bytes

    if not same_volume and free_bytes < total_bytes:
        return fail(f'目标磁盘剩余空间不足：需要 {fmt_bytes(total_bytes)}，当前可用 {fmt_bytes(free_bytes)}。')

    base_plan['ok'] = True
    return base_plan


def _copy_tree_verified(source_root, target_dir, dir_rels, file_items, total_bytes, *,
                        cancelled=lambda: False, progress=lambda info: None):
    src_root = Path(source_root)
    dst_root = Path(target_dir)
    total_files = len(file_items)
    files_done = 0
    bytes_done = 0
    last_report = 0.0

    def emit(current_name='', *, force=False):
        nonlocal last_report
        now = time.monotonic()
        if force or now - last_report >= 0.12:
            last_report = now
            progress({
                'phase': 'copying',
                'files_done': files_done,
                'files_total': total_files,
                'bytes_done': bytes_done,
                'bytes_total': total_bytes,
                'current': current_name,
            })

    emit('', force=True)
    try:
        dst_root.mkdir(parents=False, exist_ok=False)
        for rel_dir in dir_rels:
            if cancelled():
                raise MoveCancelled('已取消移动，原目录和存档均未修改。')
            (dst_root / rel_dir).mkdir(parents=True, exist_ok=True)

        for src_path, rel_posix, expected_size in file_items:
            if cancelled():
                raise MoveCancelled('已取消移动，原目录和存档均未修改。')
            dst_path = dst_root / rel_posix
            with open(src_path, 'rb') as rf, open(dst_path, 'wb') as wf:
                while True:
                    if cancelled():
                        raise MoveCancelled('已取消移动，原目录和存档均未修改。')
                    chunk = rf.read(_COPY_CHUNK_SIZE)
                    if not chunk:
                        break
                    wf.write(chunk)
                    bytes_done += len(chunk)
                    emit(src_path.name)
            shutil.copystat(src_path, dst_path)
            actual_size = dst_path.stat().st_size
            if actual_size != expected_size:
                raise OSError(f'复制校验失败，文件大小不一致：{rel_posix}')
            files_done += 1
            emit(src_path.name, force=(files_done == total_files))

        for rel_dir in reversed(dir_rels):
            try:
                shutil.copystat(src_root / rel_dir, dst_root / rel_dir)
            except OSError:
                pass
        try:
            shutil.copystat(src_root, dst_root)
        except OSError:
            pass

        if files_done != total_files or bytes_done != total_bytes:
            raise OSError('复制完成校验未通过，原资料源保持不变。')
    except BaseException:
        _force_rmtree(dst_root)
        raise


def move_source(store, source_id, dest_parent, folder_name=None, *, auto_backup=True,
                cancelled=lambda: False, progress=lambda info: None, on_before_move=None):
    """Move a source directory on disk and atomically relocate or merge its catalog records."""
    plan = plan_source_move(store, source_id, dest_parent, folder_name)
    if not plan['ok']:
        raise ValueError(plan['error'])

    source_root = Path(plan['source_root'])
    target_dir = Path(plan['target_dir'])
    dir_rels, file_items, total_bytes = _inspect_tree(source_root, cancelled=cancelled)

    old_videos = store.db.execute(
        'SELECT relative_path, size, modified FROM videos WHERE source_id=?',
        (plan['source_id'],),
    ).fetchall()
    old_media_cache = store.media_cache(plan['source_id']) if plan['mode'] == 'merge' else {}

    if on_before_move:
        on_before_move(plan)

    backup_path = None
    if auto_backup:
        before = store.path.parent / ('before-move-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.xueji')
        if not store.is_source_location(before):
            store.backup(before)
            backup_path = str(before)

    renamed = False
    if plan['same_volume']:
        progress({
            'phase': 'moving',
            'files_done': 0,
            'files_total': len(file_items),
            'bytes_done': 0,
            'bytes_total': total_bytes,
            'current': source_root.name,
        })
        try:
            os.rename(source_root, target_dir)
            renamed = True
        except OSError as exc:
            if getattr(exc, 'errno', None) == errno.EXDEV:
                _copy_tree_verified(
                    source_root, target_dir, dir_rels, file_items, total_bytes,
                    cancelled=cancelled, progress=progress,
                )
            else:
                raise OSError(f'无法直接移动资料源（可能有文件正被其他程序占用）：{exc}') from exc
    else:
        _copy_tree_verified(
            source_root, target_dir, dir_rels, file_items, total_bytes,
            cancelled=cancelled, progress=progress,
        )

    progress({
        'phase': 'committing',
        'files_done': len(file_items),
        'files_total': len(file_items),
        'bytes_done': total_bytes,
        'bytes_total': total_bytes,
        'current': '',
    })

    modified_updates = {}
    for old_rel, old_size, old_mod in old_videos:
        moved_file = target_dir / old_rel
        try:
            st = moved_file.stat()
        except OSError:
            continue
        if st.st_size == old_size and st.st_mtime != old_mod:
            modified_updates[old_rel.casefold()] = (old_size, st.st_mtime)

    try:
        if plan['mode'] == 'merge':
            dest_prefix = plan['dest_prefix']
            merged_cache = dict(old_media_cache)
            for (rel_cf, sz, old_mod), info in list(old_media_cache.items()):
                upd = modified_updates.get(rel_cf)
                if upd is not None and upd[0] == sz:
                    merged_cache[(rel_cf, sz, upd[1])] = info
            snap = scan(target_dir, cached_media=merged_cache)
            prefixed_entries = [replace(e, relative_path=f'{dest_prefix}/{e.relative_path}') for e in snap]
            prefixed_folders = [dest_prefix] + [f'{dest_prefix}/{p}' for p in snap.folders]
            db_res = store.merge_source_into(
                plan['source_id'],
                plan['target_source_id'],
                dest_prefix,
                modified_updates=modified_updates,
                scanned_entries=prefixed_entries,
                scanned_folders=prefixed_folders,
            )
            result_sid = plan['target_source_id']
            result_sname = plan['target_source_name']
        else:
            db_res = store.relocate_source_root(
                plan['source_id'],
                str(target_dir),
                modified_updates=modified_updates,
            )
            result_sid = plan['source_id']
            result_sname = plan['source_name']
    except BaseException:
        if renamed:
            try:
                os.rename(target_dir, source_root)
            except OSError:
                pass
        else:
            _force_rmtree(target_dir)
        raise

    leftovers = [] if renamed else _cleanup_old_source(source_root)
    cleanup_warning = ''
    if leftovers:
        cleanup_warning = (
            f'资料源已成功移至「{target_dir}」并完成存档更新，'
            f'但原目录有 {len(leftovers)} 项因被占用未能删除（首项：{leftovers[0]}），请稍后手动清理原目录。'
        )

    return {
        'ok': True,
        'mode': plan['mode'],
        'source_id': plan['source_id'],
        'source_name': plan['source_name'],
        'target_source_id': result_sid,
        'target_source_name': result_sname,
        'target_dir': str(target_dir),
        'dest_prefix': plan['dest_prefix'],
        'moved_videos': db_res['moved_videos'],
        'new_videos': db_res['new_videos'],
        'backup_path': backup_path,
        'cleanup_warning': cleanup_warning,
        'leftover_count': len(leftovers),
    }
