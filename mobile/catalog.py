"""Paired phone catalog operations, reusing the desktop catalog implementation."""
import base64
from datetime import datetime
import json
from pathlib import Path
import secrets

from xueji.duplicates import Candidate, candidates
from xueji.file_ops import transfer_paths
from xueji.formatting import timestamp_text
from xueji.paths import has_reparse_component, normalize_relative
from xueji.recycle import remove_candidate
from xueji.scanner import scan
from xueji.store import Store

HOST_WRITE_OPS = frozenset({
    'source_add', 'source_edit', 'source_delete',
    'paste', 'trash', 'trash_folder', 'restore',
})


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


def _coerce_recorded_at(raw):
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    s = s.replace(' ', 'T')
    if len(s) == 16 and s[10] == 'T':
        s += ':00'
    return s


def _read_recent_played(store):
    path = store.path.parent / 'ui-prefs.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        recent = data.get('recent_played', [])
        return [int(x) for x in recent if isinstance(x, int) or (isinstance(x, str) and x.isdigit())]
    except (OSError, ValueError, TypeError):
        return []


def _record_recent_played(store, vid):
    path = store.path.parent / 'ui-prefs.json'
    if store.is_source_location(path):
        return
    try:
        current = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(current, dict):
            current = {}
    except (OSError, ValueError):
        current = {}
    recent = [int(x) for x in current.get('recent_played', []) if isinstance(x, int) or (isinstance(x, str) and x.isdigit())]
    vid = int(vid)
    recent = [vid] + [x for x in recent if x != vid][:99]
    current['recent_played'] = recent
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding='utf-8')
    except OSError:
        pass


def _milk_counts_map(store):
    year_str = str(datetime.now().year)
    return {
        vid: (yc, tc)
        for vid, yc, tc in store.db.execute(
            '''SELECT video_id,
                      COALESCE(SUM(CASE WHEN substr(recorded_at,1,4)=? THEN 1 ELSE 0 END), 0),
                      COUNT(*)
               FROM milk_logs WHERE video_id IS NOT NULL GROUP BY video_id''',
            (year_str,),
        )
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
    continue_videos = []
    if top_ids:
        pb_map = store.playback_map(top_ids)
        thumb_ids = store.thumbnailed_video_ids(top_ids)
        milk_map = _milk_counts_map(store)
        for vid in top_ids:
            try:
                v = store.video(vid)
            except ValueError:
                continue
            v.pop('root', None)
            pb = pb_map.get(vid) or {}
            v['has_thumb'] = vid in thumb_ids
            v['play_position'] = pb.get('position', 0.0)
            v['play_duration'] = pb.get('duration', 0.0)
            v['play_ratio'] = pb.get('ratio', 0.0)
            yc, tc = milk_map.get(vid, (0, 0))
            v['milk_year'] = yc
            v['milk_total'] = tc
            continue_videos.append(v)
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
        rows = s.videos(
            query=p.get('q', ''),
            source_id=sid or None,
            folder=folder,
            favorite=bool(p.get('favorite', False)),
            collection_id=collection,
            tag=p.get('tag'),
            state=p.get('state'),
            recursive=bool(p.get('recursive') or collection or p.get('favorite') or continue_only),
        )
        rows = [v for v in rows if not v['missing']]
        if continue_only:
            c_ids = s.continue_watching_ids()
            c_rank = {v_id: i for i, v_id in enumerate(c_ids)}
            recent = _read_recent_played(s)
            r_rank = {v_id: i for i, v_id in enumerate(recent)}
            rows = [v for v in rows if v['id'] in c_rank]
            rows.sort(key=lambda v: (0, r_rank[v['id']]) if v['id'] in r_rank else (1, c_rank[v['id']]))
        if op == 'queue':
            if not collection and not continue_only:
                rows.sort(key=lambda v: -v['favorite'])
            return [{'id': v['id'], 'name': v['name']} for v in rows]

        vid_ids = [v['id'] for v in rows]
        thumb_ids = s.thumbnailed_video_ids(vid_ids)
        pb_map = s.playback_map(vid_ids)
        milk_map = _milk_counts_map(s)
        for row in rows:
            row.pop('root', None)
            row['has_thumb'] = row['id'] in thumb_ids
            yc, tc = milk_map.get(row['id'], (0, 0))
            row['milk_year'] = yc
            row['milk_total'] = tc
            pb = pb_map.get(row['id']) or {}
            row['play_position'] = pb.get('position', 0.0)
            row['play_duration'] = pb.get('duration', 0.0)
            row['play_ratio'] = pb.get('ratio', 0.0)

        if not collection and not continue_only:
            sort_by = str(p.get('sort') or 'favorite')
            if sort_by == 'milk':
                rows.sort(key=lambda r: (r['milk_year'], r['milk_total'], r['favorite']), reverse=True)
            elif sort_by == 'opens':
                rows.sort(key=lambda r: (r.get('opens', 0), r['favorite']), reverse=True)
            elif sort_by == 'modified':
                rows.sort(key=lambda r: r.get('modified', 0), reverse=True)
            elif sort_by == 'duration':
                rows.sort(key=lambda r: r.get('duration') or 0, reverse=True)
            elif sort_by == 'size':
                rows.sort(key=lambda r: r.get('size', 0), reverse=True)
            elif sort_by == 'name':
                rows.sort(key=lambda r: r['name'].casefold())
            else:
                rows.sort(key=lambda v: -v['favorite'])

        dirs = []
        if sid and not p.get('recursive'):
            meta = s.folder_metadata()
            dirs = s.child_folders(sid, folder)
            for d in dirs:
                d.update(meta.get((sid, d['relative_path'].casefold()), {}))
            dirs.sort(key=lambda d: (-d.get('pinned', 0), -d.get('favorite', 0)))
        elif p.get('favorite') or p.get('tag'):
            meta = s.folder_metadata()
            covers = s.navigation_covers()
            folder_prefix = (normalize_relative(folder).casefold() + '/') if folder else ''
            wanted_tag = p.get('tag', '').casefold() if p.get('tag') else ''
            for source in s.sources():
                source_id = source['id']
                if sid and source_id != sid:
                    continue
                for path in s.folders(source_id):
                    m = meta.get((source_id, path.casefold()), {})
                    if p.get('favorite') and not m.get('favorite'):
                        continue
                    if wanted_tag and wanted_tag not in [t.casefold() for t in m.get('tags', [])]:
                        continue
                    if folder_prefix and not path.casefold().startswith(folder_prefix):
                        continue
                    cover_id = covers.get((source_id, path.casefold()))
                    dirs.append({
                        'source': source_id,
                        'name': path.rsplit('/', 1)[-1],
                        'relative_path': path,
                        'cover_ids': [cover_id] if cover_id is not None else [],
                        **m,
                    })
            dirs.sort(key=lambda d: (-d.get('pinned', 0), -d.get('favorite', 0), d['name'].casefold()))

        payload = {'videos': rows, 'folders': dirs, 'tags': s.tags(sid or None)}
        if p.get('include_home'):
            payload['home'] = _home_payload(s, allow_file_ops)
        return payload

    if op == 'duplicates':
        raw_prec = p.get('precision', 'seconds')
        precision = 'milliseconds' if raw_prec in ('ms', 'milliseconds') else 'seconds'
        same_res = bool(p.get('same_resolution', False))
        scan_all = bool(p.get('all'))
        groups = candidates(
            s.db,
            precision,
            source_id=None if scan_all else (sid or None),
            folder='' if scan_all else folder,
            same_resolution=same_res,
        )
        if scan_all and sid:
            groups = [g for g in groups if g[0][0] == sid]
        source_roots = {src['id']: Path(src['root']) for src in s.sources()}
        result = []
        for (group_sid, _, _), rows in groups:
            root = source_roots.get(group_sid)
            group_items = []
            for r in rows:
                try:
                    rel = r.path.relative_to(root).as_posix() if root else r.path.name
                except ValueError:
                    rel = s.video(r.video_id)['relative_path']
                group_items.append({
                    'id': r.video_id,
                    'name': r.path.name,
                    'width': r.width,
                    'height': r.height,
                    'size': r.size,
                    'ms': r.ms,
                    'stamp': [group_sid, rel, r.size, r.modified],
                })
            result.append(group_items)
        return result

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
        return {
            'years': s.milk_years(),
            'summary': s.milk_summary(year=year),
            'timeline': s.milk_timeline(year=year, month=month, video_id=filter_vid, query=q),
            'videos': s.milk_video_stats(year=year, month=month, query=q),
        }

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
        rec_at = _coerce_recorded_at(p.get('recorded_at'))
        milk_entry = s.add_milk_log(vid, position=pos, note=note, recorded_at=rec_at)
    elif op == 'count':
        s.set_like_count(int(p['value']), vid=vid)
    elif op == 'edit':
        s.edit_video(vid, p['tags'], p['notes'], p['state'])
    elif op == 'tags':
        s.set_video_tags(vid, p['tags'])
    elif op == 'open':
        s.record_video_open(vid)
        _record_recent_played(s, vid)
    elif op == 'progress':
        if p.get('stamp') != stamp:
            raise ValueError('资料已变化')
        s.save_playback(v, float(p['position']), float(p['duration']))
        _record_recent_played(s, vid)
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
