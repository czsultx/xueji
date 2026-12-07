"""Paired phone catalog operations, using the desktop catalog implementation."""
import base64
from datetime import datetime
from pathlib import Path
import secrets
from xueji.store import Store
from xueji.paths import normalize_relative
from xueji.scanner import scan
from xueji.file_ops import catalog_transfer
from xueji.duplicates import Candidate, candidates
from xueji.recycle import remove_candidate
from win32com.shell import shell, shellcon
from send2trash.win.modern import send2trash


def location(store, sid, rel):
    root = Path(store.source(sid)['root']).resolve(strict=True)
    path = root / normalize_relative(rel) if rel else root
    if path.resolve(strict=True) != path or not path.is_relative_to(root):
        raise ValueError('路径已重定向，请刷新目录')
    return root, path


def fingerprint(v):
    return [v['source_id'], v['relative_path'], v['size'], v['modified']]


def catalog(s, p):
    op = p['op']
    sid = int(p.get('source') or 0)
    folder = p.get('folder','')
    vid = int(p.get('id') or 0)
    if op == 'home':
        backup_dir = s.path.parent/'mobile-backups'
        return dict(sources=s.sources(),collections=s.collections(),counts=s.counts(),
                    backups=sorted((f.name for f in backup_dir.glob('*.xueji')),reverse=True))
    if op in ('list','queue'):
        collection = p.get('collection')
        rows = s.videos(query=p.get('q',''), source_id=sid or None, folder=folder,
            favorite=p.get('favorite',False), collection_id=collection, tag=p.get('tag'),
            state=p.get('state'),recursive=bool(p.get('recursive') or collection or p.get('favorite')))
        rows=[v for v in rows if not v['missing']]
        if not collection:
            rows.sort(key=lambda v:-v['favorite'])
        if op=='queue':
            return [dict(id=v['id'],name=v['name']) for v in rows]
        dirs=[]
        if sid and not p.get('recursive'):
            meta=s.folder_metadata()
            dirs=s.child_folders(sid,folder)
            for d in dirs:
                d.update(meta.get((sid,d['relative_path'].casefold()),{}))
            dirs.sort(key=lambda d:(-d.get('pinned',0),-d.get('favorite',0)))
        elif p.get('favorite') or p.get('tag'):
            meta=s.folder_metadata()
            for source in s.sources():
                source_id=source['id']
                if sid and source_id!=sid: continue
                for path in s.folders(source_id):
                    m=meta.get((source_id,path.casefold()),{})
                    if p.get('favorite') and not m.get('favorite'): continue
                    if p.get('tag') and p['tag'] not in m.get('tags',[]): continue
                    if folder and not path.casefold().startswith(folder.casefold()+'/'): continue
                    dirs.append(dict(source=source_id,name=path.rsplit('/',1)[-1],relative_path=path,cover_ids=[],**m))
            dirs.sort(key=lambda d:(-d.get('pinned',0),-d.get('favorite',0),d['name'].casefold()))
        return dict(videos=rows,folders=dirs,tags=s.tags(sid or None))
    if op=='duplicates':
        groups=candidates(s.db,p.get('precision'),source_id=None if p.get('all') else sid,folder=folder)
        if p.get('all') and sid:
            groups=[g for g in groups if g[0][0]==sid]
        return [[dict(id=r.video_id,name=r.path.name,width=r.width,height=r.height,size=r.size,ms=r.ms,
            stamp=fingerprint(s.video(r.video_id))) for r in rows] for key,rows in groups]
    if op.startswith('source_'):
        if op=='source_delete': s.delete_source(sid)
        elif op=='source_scan': s.apply_scan(sid,scan(s.source(sid)['root'],cached_media=s.media_cache(sid)))
        elif op in ('source_add','source_edit'):
            path=Path(p['root'])
            if not path.is_absolute() or len(path.drive)!=2 or not path.is_dir(): raise ValueError('请输入电脑上的有效本地磁盘目录')
            if op=='source_add': s.add_source(p['name'],str(path))
            else: s.update_source(sid,p['name'],str(path))
        else: raise ValueError('未知操作')
        return {}
    if op in ('backup','restore'):
        directory=s.path.parent/'mobile-backups'
        directory.mkdir(exist_ok=True)
        if p.get('path'):
            path=Path(p['path'])
            if len(path.drive)!=2 or not path.is_absolute() or path.suffix.lower()!='.xueji': raise ValueError('请输入本机 .xueji 备份文件的绝对路径')
            if op=='backup': s.backup(path)
            else: s.restore(path)
        elif op=='backup':
            name=datetime.now().strftime('%Y%m%d-%H%M%S-')+secrets.token_hex(2)+'.xueji'
            s.backup(directory/name)
        else:
            name=p['name']
            if Path(name).name!=name or not name.endswith('.xueji'): raise ValueError('备份名称无效')
            s.restore(directory/name)
        return {}
    if op.startswith('collection_'):
        cid=int(p.get('collection') or 0)
        if op=='collection_new': s.add_collection(p['name'])
        elif op=='collection_rename': s.rename_collection(cid,p['name'])
        elif op=='collection_delete': s.delete_collection(cid)
        elif op=='collection_add': s.add_to_collection(cid,[vid])
        elif op=='collection_remove': s.remove_from_collection(cid,[vid])
        elif op=='collection_move': s.move_in_collection(cid,vid,1 if p['down'] else -1)
        else: raise ValueError('未知操作')
        return {}
    if op in ('folder_like','folder_count','folder_pin','folder_tags','folder_open'):
        if not folder or folder not in s.folders(sid): raise ValueError('文件夹已变化')
        ref=(sid,folder)
        if op=='folder_like': s.add_like(folders=[ref])
        elif op=='folder_count': s.set_like_count(int(p['value']),folder=ref)
        elif op=='folder_pin': s.mark_folders([ref],'pinned',p['value'])
        elif op=='folder_tags': s.tag_folders([ref],p['tags'],replace=True)
        else: s.record_folder_open(sid,folder)
        return {}
    if op in ('paste','trash_folder'):
        root,src=location(s,sid,p['relative'])
        if src==root or s.path.resolve().is_relative_to(src) or any(Path(v['root']).resolve().is_relative_to(src) for v in s.sources()):
            raise ValueError('不能移动或删除资料源根目录')
        if op=='trash_folder':
            if not src.is_dir(): raise ValueError('文件夹已变化')
            send2trash(str(src))
            rel=p['relative']
            with s.db:
                for table,column in [('videos','relative_path'),('directories','relative_path'),('folder_marks','path'),('folder_tags','path'),('folder_like_bonus','path'),('folder_opens','path')]:
                    s.db.execute(f'DELETE FROM {table} WHERE source_id=? AND ({column}=? OR substr({column},1,?)=? COLLATE NOCASE)',(sid,rel,len(rel)+1,rel+'/'))
        else:
            target_sid=int(p['destination'])
            destroot,directory=location(s,target_sid,p['destFolder'])
            target=directory/src.name
            if not directory.is_dir() or directory.is_relative_to(src): raise ValueError('目标文件夹无效')
            if target==src and p.get('cut') is True: return {}
            n=0
            while target.exists() or s.db.execute('SELECT 1 FROM videos WHERE source_id=? AND relative_path=? UNION SELECT 1 FROM directories WHERE source_id=? AND relative_path=?',(target_sid,target.relative_to(destroot).as_posix(),target_sid,target.relative_to(destroot).as_posix())).fetchone():
                n+=1
                suffix=src.suffix if src.is_file() else ''
                stem=src.name[:-len(suffix)] if suffix else src.name
                target=directory/f'{stem} - 副本 ({n}){suffix}'
            flags=shellcon.FOF_MULTIDESTFILES|shellcon.FOF_NOCONFIRMMKDIR|shellcon.FOF_SILENT|shellcon.FOF_NOERRORUI|shellcon.FOF_ALLOWUNDO
            moved=p.get('cut') is True
            code,aborted=shell.SHFileOperation((0,shellcon.FO_MOVE if moved else shellcon.FO_COPY,str(src),str(target),flags,None,None))
            if code or aborted or not target.exists(): raise ValueError('文件操作未完成，请刷新资料源')
            catalog_transfer(s,src,target,target_sid,destroot,moved)
        return {}
    v=s.video(vid)
    stamp=fingerprint(v)
    if 'stamp' in p and p['stamp']!=stamp: raise ValueError('视频已变化，请重新打开')
    if op=='like': s.add_like([vid])
    elif op=='count': s.set_like_count(int(p['value']),vid=vid)
    elif op=='edit': s.edit_video(vid,p['tags'],p['notes'],p['state'])
    elif op=='tags': 
        with s.db:
            from xueji.store import clean_tags
            tags=clean_tags(p['tags'])
            s.db.execute('DELETE FROM tags WHERE video_id=?',(vid,))
            s.db.executemany('INSERT INTO tags VALUES (?,?)',[(vid,t) for t in tags])
    elif op=='open': s.record_video_open(vid)
    elif op=='progress':
        if p.get('stamp')!=stamp:raise ValueError('资料已变化')
        s.save_playback(v,float(p['position']),float(p['duration']))
        return {}
    elif op=='cover': s.set_thumbnail(v,base64.b64decode(p['png'],validate=True))
    elif op=='marker': s.save_markers(vid,s.markers(vid)+[dict(time=p['position'],title=p['title'])])
    elif op=='unmark': s.save_markers(vid,[m for m in s.markers(vid) if m!=p['marker']])
    elif op=='trash':
        if p.get('stamp')!=stamp:raise ValueError('请刷新后再次确认')
        remove_candidate(s,Candidate(Path(v['root'])/v['relative_path'],v['size'],0,0,0,vid,v['modified']),True)
        return {}
    elif op!='detail': raise ValueError('未知操作')
    v=s.video(vid)
    v.update(stamp=stamp,progress=s.playback(vid),markers=s.markers(vid))
    v.pop('root',None)
    return v
