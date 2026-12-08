"""Shared display formatting and deterministic sorting helpers."""


def size_text(size):
    value = float(max(0, size or 0))
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if value < 1024 or unit == 'TB':
            return f'{value:.0f} {unit}' if unit == 'B' else f'{value:.1f} {unit}'
        value /= 1024


def clock_text(seconds):
    total = max(0, int(seconds or 0))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f'{hours}:{minutes:02}:{secs:02}' if hours else f'{minutes:02}:{secs:02}'


def timestamp_text(seconds):
    total = max(0, int(seconds or 0))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f'{hours:02}:{minutes:02}:{secs:02}'


def duration_text(ms):
    seconds, fraction = divmod(max(0, int(ms or 0)), 1000)
    return f'{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}.{fraction:03}'


def media_summary(row):
    seconds = int(row.get('duration') or 0)
    duration = (
        f'{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}'
        if seconds >= 3600
        else f'{seconds // 60}:{seconds % 60:02}'
    ) if row.get('duration') else '时长未知'
    resolution = (
        f'{row["width"]}×{row["height"]}'
        if row.get('width') and row.get('height')
        else '分辨率未知'
    )
    return f'{duration}  ·  {size_text(row["size"])}  ·  {resolution}'


def duplicate_sort_key(row, rule='最高分辨率'):
    pixels = -(row.width or 0) * (row.height or 0)
    name_key = (len(row.path.name), row.path.name.casefold(), row.video_id)
    if rule == '最小文件':
        return (row.size, pixels, *name_key)
    if rule == '最大文件':
        return (-row.size, pixels, *name_key)
    return (pixels, -row.size, *name_key)
