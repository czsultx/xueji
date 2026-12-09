"""List equal-duration videos in the same archived folder."""
import argparse
from html import escape
import os
from pathlib import Path
import sqlite3
import sys
import webbrowser

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xueji.duplicates import candidates, duration_text
from xueji.formatting import duplicate_sort_key


def report(database, *, same_resolution=False):
    database = Path(database)
    if not database.is_file():
        raise FileNotFoundError(f'未找到学迹数据库：{database}')
    uri = database.resolve().as_uri() + '?mode=ro'
    try:
        db = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        db = sqlite3.connect(uri + '&immutable=1', uri=True)
    try:
        results = {
            mode: candidates(db, mode, same_resolution=same_resolution)
            for mode in ('seconds', 'milliseconds')
        }
    finally:
        db.close()
    desc = '按时长匹配同一文件夹内的重复视频（含同分辨率），供人工核对。' if same_resolution else '按时长匹配同一文件夹内分辨率不同的视频，供人工核对。'
    body = [f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>同文件夹视频查重</title><style>
    body{{font:16px/1.6 "Microsoft YaHei",sans-serif;color:#263444;max-width:1100px;margin:32px auto;padding:0 18px}}
    h2{{font-size:17px;overflow-wrap:anywhere}}article{{margin:32px 0}}table{{border-collapse:collapse;width:100%}}
    th,td{{text-align:left;padding:7px;border-bottom:1px solid #ccd2da}}td:first-child{{overflow-wrap:anywhere}}td+td{{white-space:nowrap}}
    label{{margin-right:18px;cursor:pointer}}.results{{display:none}}
    #seconds:checked~.seconds,#milliseconds:checked~.milliseconds{{display:block}}</style>
    <h1>同文件夹视频查重</h1><p>{escape(desc)}</p>
    <strong>匹配精度</strong>
    <input type="radio" name="precision" id="seconds" checked><label for="seconds">整秒</label>
    <input type="radio" name="precision" id="milliseconds"><label for="milliseconds">毫秒</label>''']
    counts = {}
    for mode in ('seconds', 'milliseconds'):
        matches = results[mode]
        total = sum(len(rows) for _, rows in matches)
        counts[mode] = len(matches), total
        body.append(f'<section class="results {mode}"><p><b>{len(matches)} 组 · {total} 个候选视频</b></p>')
        for (_, _, bucket), rows in matches:
            label = duration_text(bucket * 1000).split('.')[0] if mode == 'seconds' else duration_text(bucket)
            body.append(f'<article><h2>{escape(str(rows[0].path.parent))}</h2><p>匹配时长 {label}</p><table><tr><th>文件名</th><th>实际时长</th><th>分辨率</th><th>大小</th></tr>')
            for row in sorted(rows, key=duplicate_sort_key):
                body.append(f'<tr><td>{escape(row.path.name)}</td><td>{duration_text(row.ms)}</td><td>{row.width} × {row.height}</td><td>{row.size/1024**2:,.1f} MiB</td></tr>')
            body.append('</table></article>')
        body.append('</section>')
    body.append('</html>')
    return '\n'.join(body), counts


def main():
    default_db = Path(os.environ.get('LOCALAPPDATA') or str(Path.home())) / 'XueJi' / 'library.sqlite3'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=default_db)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--same-resolution', action='store_true', help='也包含分辨率相同的等时长视频')
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    try:
        page, counts = report(args.database, same_resolution=args.same_resolution)
    except FileNotFoundError as exc:
        print(f'错误：{exc}', file=sys.stderr)
        sys.exit(1)
    args.output.write_text(page, encoding='utf-8')
    print(counts)
    if args.open:
        webbrowser.open(args.output.resolve().as_uri())


if __name__ == '__main__':
    main()
