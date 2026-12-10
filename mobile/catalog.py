"""Paired phone catalog operations, reusing the desktop catalog implementation."""
import base64
from datetime import datetime
from pathlib import Path
import secrets

from xueji.catalog_service import (
    build_milk_stats_payload,
    coerce_recorded_at,
    enrich_videos,
    scan_duplicates_payload,
    sort_videos,
)
from xueji.duplicates import Candidate
from xueji.file_ops import transfer_paths
from xueji.formatting import timestamp_text
from xueji.paths import has_reparse_component, normalize_relative
from xueji.prefs import load_prefs, record_recent_played, safe_int
from xueji.recycle import remove_candidate
from xueji.scanner import scan
from xueji.store import Store

_MAX_AUTO_MOBILE_BACKUPS = 10


def location(store, sid, rel):
    root = Path(store.source(sid)['root']).resolve(strict=True)
    if not rel:
        return root, root, ''
    norm = normalize_relative(rel)
    if has_reparse_component(root, norm):
        raise ValueError('路径已重定向，请刷新目录')
    path = (root / norm).resolve(strict=True)
    if not path.is_relative_to(root):
        raise ValueError('路径已重定向，请刷新目录')
    return root, path, norm


def fingerprint(video):
    return [video['source_id'], video['relative_path'], video['size'], video['modified']]


def _read_recent_played(store):
    recent = load_prefs(store.path).get('recent_played', [])
    return [
        int(x) for x in recent
        if (isinstance(x, int) and not isinstance(x, bool)) or (isinstance(x, str) and x.isdigit())
    ]


def _meta_payload(store, allow_file_ops):
    return {
        'sources': store.sources(),
        'collections': store.collections(),
        'allow_file_ops': bool(allow_file_ops),
    }


def _home_payload(store, allow_file_ops):
    backup_dir = store.path.parent / 'mobile-backups'
    backups = sorted((f.name for f in backup_dir.glob('*.xueji')), reverse=True) if backup_dir.is_dir() else []
    c_ids = store.continue_watching_ids()
    c_pos = {vid: idx for idx, vid in enumerate(c_ids)}
    recent = _read_recent_played(store)
    recent_pos = {vid: idx for idx, vid in enumerate(recent)}
    c_ids.sort(key=lambda vid: (0, recent_pos[vid]) if vid in recent_pos else (1, c_pos[vid]))
    top_ids = c_ids[:8]
    continue_videos = store.videos_by_ids(top_ids, include_missing=False) if top_ids else []
    enrich_videos(store, continue_videos)
    return {
        'sources': store.sources(),
        'collections': store.collections(),
        'counts': store.counts(),
        'backups': backups,
        'allow_file_ops': bool(allow_file_ops),
        'continue_videos': continue_videos,
    }


def _require_file_ops(allow_file_ops):
    if not allow_file_ops:
        raise PermissionError('当前为安全共享模式，请在电脑端勾选“允许手机端管理文件与资料源”后再试。')


def _prune_auto_backups(directory):
    files = sorted(directory.glob('*.xueji'), key=lambda p: p.name, reverse=True)
    for stale in files[_MAX_AUTO_MOBILE_BACKUPS:]:
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass


def _sort_mobile_rows(rows, sort_by, *, collection=None, continue_only=False):
    if collection or continue_only:
        return rows
    key = str(sort_by or 'favorite')
    if key == 'name':
        rows.sort(key=lambda r: r['name'].casefold())
        return rows
    if key in ('milk', 'opens', 'modified', 'duration', 'size'):
        return sort_videos(rows, key, False)
    rows.sort(key=lambda r: (-r.get('favorite', 0), r['name'].casefold()))
    return rows


def catalog(s, p, *, allow_file_ops=False):
    if not isinstance(p, dict) or not isinstance(p.get('op'), str):
        raise ValueError('请求格式无效')
    op = p['op']
    sid = int(p.get('source') or 0)
    folder = p.get('folder') or ''
    vid = int(p.get('id') or 0)

    if op == 'home':
        return _home_payload(s, allow_file_ops)

    if op in ('list', 'queue'):
        collection = p.get('collection')
        if collection is not None:
            collection = int(collection)
        continue_only = bool(p.get('continue_watching'))
        sort_by = str(p.get('sort') or 'favorite')
        sql_sort = (
            'name_only' if sort_by == 'name'
            else sort_by if sort_by in ('milk', 'opens', 'modified', 'duration', 'size')
            else 'favorite'
        )
        limit = safe_int(p.get('limit'), 0) or None if op == 'list' else None
        offset = max(0, safe_int(p.get('offset'), 0)) if op == 'list' else 0

        if continue_only:
            c_ids = s.continue_watching_ids()
            rows = s.videos(
                query=p.get('q', ''),
                source_id=sid or None,
                folder=folder,
                favorite=bool(p.get('favorite', False)),
                tag=p.get('tag'),
                state=p.get('state'),
                recursive=True,
                video_ids=c_ids,
                include_missing=False,
            )
            c_rank = {v_id: i for i, v_id in enumerate(c_ids)}
            recent = _read_recent_played(s)
            r_rank = {v_id: i for i, v_id in enumerate(recent)}
            rows.sort(key=lambda v: (0, r_rank[v['id']]) if v['id'] in r_rank else (1, c_rank[v['id']]))
            total_videos = len(rows)
            if op == 'queue':
                return [{'id': v['id'], 'name': v['name']} for v in rows]
            if limit is not None:
                rows = rows[offset:offset + limit]
        else:
            result = s.videos(
                query=p.get('q', ''),
                source_id=sid or None,
                folder=folder,
                favorite=bool(p.get('favorite', False)),
                collection_id=collection,
                tag=p.get('tag'),
                state=p.get('state'),
                recursive=bool(p.get('recursive') or collection or p.get('favorite')),
                include_missing=False,
                limit=limit,
                offset=offset,
                sort=sql_sort,
                sort_desc=False,
                with_total=(op == 'list'),
            )
            if op == 'queue':
                return [{'id': v['id'], 'name': v['name']} for v in result]
            rows, total_videos = result

        enrich_videos(s, rows)

        dirs = []
        tags = []
        if offset == 0:
            if sid and not p.get('recursive'):
                meta = s.folder_metadata()
                dirs = s.child_folders(sid, folder)
                for d in dirs:
                    d.update(meta.get((sid, d['relative_path'].casefold()), {}))
                dirs.sort(key=lambda d: (-d.get('pinned', 0), -d.get('favorite', 0)))
            elif p.get('favorite') or p.get('tag'):
                meta = s.folder_metadata()
                folder_prefix = (normalize_relative(folder).casefold() + '/') if folder else ''
                wanted_tag = p.get('tag', '').casefold() if p.get('tag') else ''
                matched_keys = []
                for (source_id, path_cf), m in meta.items():
                    if sid and source_id != sid:
                        continue
                    if p.get('favorite') and not m.get('favorite'):
                        continue
                    if wanted_tag and wanted_tag not in (t.casefold() for t in m.get('tags', ())):
                        continue
                    if folder_prefix and not path_cf.startswith(folder_prefix):
                        continue
                    matched_keys.append((source_id, path_cf, m))
                if matched_keys:
                    covers = s.navigation_covers()
                    canon_map = {}
                    for source_id in {k[0] for k in matched_keys}:
                        for path in s.folders(source_id):
                            canon_map[(source_id, path.casefold())] = path
                    for source_id, path_cf, m in matched_keys:
                        canon = canon_map.get((source_id, path_cf))
                        if not canon:
                            continue
                        cover_id = covers.get((source_id, path_cf))
                        dirs.append({
                            'source': source_id,
                            'name': canon.rsplit('/', 1)[-1],
                            'relative_path': canon,
                            'cover_ids': [cover_id] if cover_id is not None else [],
                            **m,
                        })
                    dirs.sort(key=lambda d: (-d.get('pinned', 0), -d.get('favorite', 0), d['name'].casefold()))
            tags = s.tags(sid or None)

        payload = {
            'videos': rows,
            'folders': dirs,
            'tags': tags,
            'total_videos': total_videos,
            'has_more': (offset + len(rows)) < total_videos,
        }
        if offset == 0:
            if p.get('include_home'):
                payload['home'] = _home_payload(s, allow_file_ops)
            elif p.get('include_meta'):
                payload['meta'] = _meta_payload(s, allow_file_ops)
        return payload

    if op == 'duplicates':
        data = scan_duplicates_payload(
            s,
            precision=p.get('precision', 'seconds'),
            same_resolution=bool(p.get('same_resolution', False)),
            scan_all=bool(p.get('all')),
            source_id=sid or None,
            folder=folder,
        )
        return [
            [{
                'id': item['id'],
                'name': item['name'],
                'width': item['width'],
                'height': item['height'],
                'size': item['size'],
                'ms': item['ms'],
                'stamp': item['stamp'],
            } for item in grp]
            for grp in data['groups']
        ]

    if op.startswith('source_'):
        if op == 'source_scan':
            s.apply_scan(sid, scan(s.source(sid)['root'], cached_media=s.media_cache(sid)))
        elif op == 'source_delete':
            _require_file_ops(allow_file_ops)
            s.delete_source(sid)
        elif op in ('source_add', 'source_edit'):
            _require_file_ops(allow_file_ops)
            path = Path(p['root'])
            if not path.is_absolute() or len(path.drive) != 2 or not path.is_dir():
                raise ValueError('请输入电脑上的有效本地磁盘目录')
            try:
                if s.path.resolve().is_relative_to(path.resolve()):
                    raise ValueError('资料源目录不能包含学迹数据库所在位置')
            except OSError:
                pass
            if op == 'source_add':
                s.add_source(p['name'], str(path))
            else:
                s.update_source(sid, p['name'], str(path))
        else:
            raise ValueError('未知操作')
        return {}

    if op in ('backup', 'restore'):
        directory = s.path.parent / 'mobile-backups'
        directory.mkdir(exist_ok=True)
        if op == 'restore' or p.get('path'):
            _require_file_ops(allow_file_ops)
        if p.get('path'):
            path = Path(p['path'])
            if len(path.drive) != 2 or not path.is_absolute() or path.suffix.lower() != '.xueji':
                raise ValueError('请输入本机 .xueji 备份文件的绝对路径')
            if op == 'backup':
                s.backup(path)
            else:
                s.restore(path)
        elif op == 'backup':
            name = datetime.now().strftime('%Y%m%d-%H%M%S-') + secrets.token_hex(2) + '.xueji'
            s.backup(directory / name)
            _prune_auto_backups(directory)
        else:
            name = p['name']
            if Path(name).name != name or not name.endswith('.xueji'):
                raise ValueError('备份名称无效')
            s.restore(directory / name)
        return {}

    if op.startswith('collection_'):
        cid = int(p.get('collection') or 0)
        if op == 'collection_new':
            s.add_collection(p['name'])
        elif op == 'collection_rename':
            s.rename_collection(cid, p['name'])
        elif op == 'collection_delete':
            s.delete_collection(cid)
        elif op == 'collection_add':
            s.add_to_collection(cid, [vid])
        elif op == 'collection_remove':
            s.remove_from_collection(cid, [vid])
        elif op == 'collection_move':
            s.move_in_collection(cid, vid, 1 if p['down'] else -1)
        else:
            raise ValueError('未知操作')
        return {}

    if op in ('folder_like', 'folder_count', 'folder_pin', 'folder_tags', 'folder_open'):
        if not folder:
            raise ValueError('文件夹已变化')
        norm_folder = normalize_relative(folder)
        known = {f.casefold(): f for f in s.folders(sid)}
        canonical = known.get(norm_folder.casefold())
        if canonical is None:
            raise ValueError('文件夹已变化')
        ref = (sid, canonical)
        if op == 'folder_like':
            s.add_like(folders=[ref])
        elif op == 'folder_count':
            s.set_like_count(int(p['value']), folder=ref)
        elif op == 'folder_pin':
            s.mark_folders([ref], 'pinned', bool(p['value']))
        elif op == 'folder_tags':
            s.tag_folders([ref], p['tags'], replace=True)
        else:
            s.record_folder_open(sid, canonical)
        return {}

    if op in ('paste', 'trash_folder'):
        _require_file_ops(allow_file_ops)
        root, src, norm_rel = location(s, sid, p['relative'])
        if not norm_rel or src == root or s.path.resolve().is_relative_to(src):
            raise ValueError('不能移动或删除资料源根目录')
        for lib in s.sources():
            try:
                if Path(lib['root']).resolve().is_relative_to(src):
                    raise ValueError('不能移动或删除资料源根目录')
            except OSError:
                pass
        if op == 'trash_folder':
            if not src.is_dir():
                raise ValueError('文件夹已变化')
            from send2trash.win.modern import send2trash
            send2trash(str(src))
            if src.exists():
                raise OSError('系统未能将文件夹移入回收站，存档保持不变')
            s.delete_folder_tree(sid, norm_rel)
        else:
            target_sid = int(p['destination'])
            dest_folder = p.get('destFolder') or ''
            transfer_paths(s, [src], p.get('cut') is True, target_sid, dest_folder, hwnd=0)
        return {}

    if op == 'milk_stats':
        raw_year = p.get('year')
        year = None if raw_year in (None, '') else int(raw_year)
        raw_month = p.get('month')
        month = None if raw_month in (None, '') else int(raw_month)
        filter_vid = int(p['video_id']) if p.get('video_id') not in (None, '') else None
        q = str(p.get('q') or '')
        return build_milk_stats_payload(
            s,
            year=year,
            month=month,
            video_id=filter_vid,
            query=q,
            include_daily=False,
            include_counts=False,
        )

    if op == 'milk_update':
        rec = coerce_recorded_at(p.get('recorded_at')) if 'recorded_at' in p else None
        note_val = str(p.get('note') or '') if 'note' in p else None
        s.update_milk_log(int(p['log_id']), note=note_val, recorded_at=rec)
        return {'ok': True}

    if op == 'milk_delete':
        if not s.delete_milk_log(int(p.get('log_id') or 0)):
            raise ValueError('牛奶记录不存在')
        return {'ok': True}

    v = s.video(vid)
    stamp = fingerprint(v)
    if 'stamp' in p and p['stamp'] != stamp:
        raise ValueError('视频已变化，请重新打开')

    milk_entry = None
    if op == 'like':
        s.add_like([vid])
    elif op == 'milk':
        pos = float(p.get('position') or 0.0)
        note = str(p.get('note') or '')
        rec_at = coerce_recorded_at(p.get('recorded_at'))
        milk_entry = s.add_milk_log(vid, position=pos, note=note, recorded_at=rec_at)
    elif op == 'count':
        s.set_like_count(int(p['value']), vid=vid)
    elif op == 'edit':
        s.edit_video(vid, p['tags'], p['notes'], p['state'])
    elif op == 'tags':
        s.set_video_tags(vid, p['tags'])
    elif op == 'open':
        s.record_video_open(vid)
        record_recent_played(s, vid)
    elif op == 'progress':
        if p.get('stamp') != stamp:
            raise ValueError('资料已变化')
        s.save_playback(v, float(p['position']), float(p['duration']))
        record_recent_played(s, vid)
        return {}
    elif op == 'cover':
        s.set_thumbnail(v, base64.b64decode(p['png'], validate=True))
    elif op == 'marker':
        pos = float(p['position'])
        raw_title = str(p.get('title') or '').strip()
        title = raw_title or ('标记 ' + timestamp_text(pos))
        s.save_markers(vid, s.markers(vid) + [{'time': pos, 'title': title}])
    elif op == 'unmark':
        target = p.get('marker')
        if not isinstance(target, dict) or 'time' not in target:
            raise ValueError('标记参数无效')
        target_time = float(target['time'])
        target_title = str(target.get('title') or '')
        existing = s.markers(vid)
        removed = False
        kept = []
        for m in existing:
            if not removed and abs(float(m['time']) - target_time) < 1e-3 and m['title'] == target_title:
                removed = True
                continue
            kept.append(m)
        s.save_markers(vid, kept)
    elif op == 'trash':
        _require_file_ops(allow_file_ops)
        if p.get('stamp') != stamp:
            raise ValueError('请刷新后再次确认')
        remove_candidate(s, Candidate(Path(v['root']) / v['relative_path'], v['size'], 0, 0, 0, vid, v['modified']), True)
        return {}
    elif op != 'detail':
        raise ValueError('未知操作')

    v = s.video(vid)
    v.update(
        stamp=stamp,
        progress=s.playback(vid),
        markers=s.markers(vid),
        milk=s.video_milk_counts(vid),
    )
    if milk_entry is not None:
        v['milk_entry'] = milk_entry
    v.pop('root', None)
    return v
