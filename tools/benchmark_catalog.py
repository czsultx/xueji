"""Synthetic offline catalog benchmark for Classic Tk and Desktop 2.0. Never opens user catalogs or media."""
import argparse
import gc
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import tkinter as tk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import xueji
from xueji.app import Application
from xueji.store import Store
from xueji.web_desktop import DesktopController
from tools.make_icon import png


def _git_sha():
    try:
        out = subprocess.check_output(
            ['git', 'rev-parse', '--short', 'HEAD'],
            cwd=str(Path(__file__).resolve().parents[1]),
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or 'unknown'
    except Exception:
        return 'unknown'


def _populate_synthetic(store, base, count):
    sources = [store.add_source(f'模拟盘{i+1}', str(base / f'absent-drive-{i}')) for i in range(4)]
    rows = []
    folders = set()
    for i in range(count):
        sid = sources[i % 4]
        course = (i // 4) // 50
        folder = f'课程{course:05}/章节{(i//4)%5}'
        name = f'视频{i:06}.mp4'
        rows.append((
            i + 1, sid, f'{folder}/{name}', name, 512 * 1024 * 1024,
            f'内容摘要 {i}，用于性能测试', '在学' if i % 3 == 0 else '未学',
        ))
        folders.update([(sid, folder.split('/')[0]), (sid, folder)])
    with store.db:
        store.db.executemany(
            'INSERT INTO videos(id,source_id,relative_path,name,size,notes,state) VALUES(?,?,?,?,?,?,?)',
            rows,
        )
        store.db.executemany(
            'INSERT INTO directories(source_id,relative_path) VALUES(?,?)',
            sorted(folders),
        )
        store.db.executemany(
            'INSERT INTO tags(video_id,tag) VALUES(?,?)',
            [(i + 1, f'标签{i%12}') for i in range(count)],
        )
        store.db.executemany(
            'INSERT INTO favorites(video_id) VALUES(?)',
            [(i + 1,) for i in range(0, count, 10)],
        )
        store.db.executemany(
            'INSERT INTO media_info(video_id,size,modified,duration,width,height) VALUES(?,?,?,?,?,?)',
            [(r[0], r[4], 0.0, 600.0 + (r[0] % 300), 1920, 1080) for r in rows[:min(count, 2000)]],
        )
        store.db.executemany(
            'INSERT INTO playback(video_id,position,duration,size,modified,relative_path) VALUES(?,?,?,?,?,?)',
            [(r[0], 120.0, 600.0, r[4], 0.0, r[2]) for r in rows[:min(count, 100)]],
        )
        store.db.executemany(
            'INSERT INTO milk_logs(video_id,video_name,source_name,relative_path,recorded_at,position,note) VALUES(?,?,?,?,?,?,?)',
            [
                (r[0], r[3], f'模拟盘{(r[0]-1)%4+1}', r[2], f'2026-{(i%12)+1:02d}-{(i%28)+1:02d} 20:00:00', 42.0, '')
                for i, r in enumerate(rows[:min(count, 500)])
            ],
        )
    cid = store.add_collection('核心专题')
    store.add_to_collection(cid, [r[0] for r in rows[:min(count, 50)]])
    pixels = bytearray()
    for y in range(144):
        for x in range(256):
            pixels.extend((x, y, (x + y) % 256, 255))
    frame = png(256, 144, pixels)
    with store.db:
        store.db.executemany(
            'INSERT INTO thumbnails(video_id,image,size,modified,relative_path) VALUES(?,?,?,?,?)',
            [(r[0], frame, r[4], 0, r[2]) for r in rows[:512]],
        )
    return sources, len(folders), cid


def benchmark(count, mode='both'):
    with tempfile.TemporaryDirectory(prefix='xueji-benchmark-') as temp:
        base = Path(temp)
        store = Store(base / 'synthetic.sqlite3')
        root = None
        ctrl = None
        try:
            sources, folder_count, cid = _populate_synthetic(store, base, count)
            timings = {}
            desktop2_timings = {}

            if mode in ('classic', 'both'):
                root = tk.Tk()
                root.attributes('-alpha', 0)
                root.geometry('1400x820+0+0')
                errors = []
                root.report_callback_exception = lambda *args: errors.append(str(args[1]))

                def measure(name, action, repetitions=3):
                    # Warmup pass so SQLite page cache and Tk widgets are hot.
                    action()
                    root.update()
                    values = []
                    for _ in range(repetitions):
                        started = time.perf_counter()
                        action()
                        root.update()
                        values.append(round((time.perf_counter() - started) * 1000, 1))
                    timings[name] = {'median_ms': statistics.median(values), 'samples_ms': values}

                started = time.perf_counter()
                app = Application(root, store)
                root.geometry('1400x820+0+0')
                root.update()
                timings['startup'] = {'median_ms': round((time.perf_counter() - started) * 1000, 1)}
                measure('all_videos_refresh', app.refresh_videos)

                def search_many():
                    app.search_var.set('视频000')
                    app.run_search()
                measure('search_1000_matches', search_many)

                def search_zero():
                    app.search_var.set('不存在的关键词xyz999')
                    app.run_search()
                measure('search_0_matches', search_zero)

                app.search_var.set('')
                app.run_search()
                app.navigate(f'source:{sources[0]}')
                measure('source_root_refresh', app.refresh_videos)
                app.navigate(f'folder:{sources[0]}:课程00000/章节0')
                measure('leaf_folder_refresh', app.refresh_videos)
                app.navigate('favorites')
                measure('favorites_root_refresh', app.refresh_videos)
                measure('full_navigation_refresh', app.refresh_all)
                if errors:
                    raise RuntimeError(errors)

            if mode in ('desktop2', 'both'):
                ctrl = DesktopController(store.path)

                def measure_d2(name, op, payload=None, repetitions=5):
                    p = dict(payload or {})
                    ctrl.handle(op, p)  # warmup
                    values = []
                    for _ in range(repetitions):
                        started = time.perf_counter()
                        ctrl.handle(op, dict(p))
                        values.append(round((time.perf_counter() - started) * 1000, 2))
                    desktop2_timings[name] = {'median_ms': statistics.median(values), 'samples_ms': values}

                measure_d2('bootstrap', 'bootstrap')
                measure_d2('list_all', 'list')
                measure_d2('list_search_1000', 'list', {'q': '视频000'})
                measure_d2('list_search_0', 'list', {'q': '不存在的关键词xyz999'})
                measure_d2('list_source_root', 'list', {'source_id': sources[0]})
                measure_d2('list_leaf_folder', 'list', {'source_id': sources[0], 'folder': '课程00000/章节0'})
                measure_d2('list_favorites', 'list', {'favorite': True})
                measure_d2('list_favorites_tree', 'list', {'favorite': True, 'favorite_tree': True})
                measure_d2('list_collection', 'list', {'collection_id': cid})
                measure_d2('milk_stats', 'milk_stats')
                measure_d2('duplicates_scan', 'duplicates_scan', {'all': True})

            result = dict(
                videos=count,
                sources=4,
                folders=folder_count,
                favorites=(count + 9) // 10,
                cached_covers=min(count, 512),
                database_mb=round(store.path.stat().st_size / 1048576, 2),
            )
            if timings:
                result['classic_timings'] = timings
            if desktop2_timings:
                result['desktop2_timings'] = desktop2_timings
            return result
        finally:
            if ctrl is not None:
                ctrl.shutdown()
            if root is not None:
                root.destroy()
            store.close()
            gc.collect()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--counts', type=int, nargs='+', default=[5000, 20000, 50000])
    parser.add_argument('--mode', choices=('classic', 'desktop2', 'both'), default='both')
    parser.add_argument('--output', default='docs/benchmark-catalog.json')
    args = parser.parse_args()
    report = {
        'version': xueji.__version__,
        'git_sha': _git_sha(),
        'platform': platform.platform(),
        'python': platform.python_version(),
        'mode': args.mode,
        'method': 'Synthetic local SQLite; four nonexistent source roots; 10% favorites; media_info/playback/milk_logs/collections populated; 512 generated covers; 1 warmup pass followed by median of warm timings. No real video decoding or disk scanning.',
        'results': [],
    }
    for count in args.counts:
        result = benchmark(count, mode=args.mode)
        report['results'].append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
