"""Build a favorites-only hierarchy from archived records; never access disks."""


def favorite_nodes(videos):
    nodes = {}
    paths = {}
    for video in videos:
        sid = video['source_id']
        key = f'favsource:{sid}'
        nodes.setdefault(key, dict(name=video['source_name'], source_name=video['source_name'],
                                  relative_path='', kind='资料盘', parent='favorites', video_count=0,
                                  scope={'favorite': True, 'source_id': sid}))['video_count'] += 1
        ancestors = [key]
        parent, path = key, ''
        for part in video['relative_path'].split('/')[:-1]:
            candidate = f'{path}/{part}' if path else part
            path = paths.setdefault((sid, candidate.casefold()), candidate)
            key = f'favfolder:{sid}:{path}'
            nodes.setdefault(key, dict(name=path.split('/')[-1], source_name=video['source_name'],
                                      relative_path=path, kind='文件夹', parent=parent, video_count=0,
                                      scope={'favorite': True, 'source_id': sid, 'folder': path}))['video_count'] += 1
            parent = key
            ancestors.append(key)
        if video.get('cover_id') is not None:
            for ancestor in ancestors:
                covers = nodes[ancestor].setdefault('cover_ids', [])
                if len(covers) < 4:
                    covers.append(video['cover_id'])
    # Order parents before children and keep sources/folders deterministically sorted by name/path.
    ordered_keys = sorted(
        nodes,
        key=lambda k: (
            nodes[k]['source_name'].casefold(),
            nodes[k]['scope']['source_id'],
            0 if not nodes[k]['relative_path'] else 1,
            nodes[k]['relative_path'].count('/'),
            nodes[k]['relative_path'].casefold(),
        ),
    )
    return {k: nodes[k] for k in ordered_keys}
