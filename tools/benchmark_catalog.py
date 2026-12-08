"""Synthetic offline catalog benchmark. Never opens user catalogs or media."""
import argparse
import gc
import json
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
import tkinter as tk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xueji.app import Application
from xueji.store import Store
from tools.make_icon import png


def benchmark(count):
    with tempfile.TemporaryDirectory(prefix='xueji-benchmark-') as temp:
        base = Path(temp)
        store = Store(base / 'synthetic.sqlite3')
        root = None
        try:
            sources = [store.add_source(f'模拟盘{i+1}', str(base / f'absent-drive-{i}')) for i in range(4)]
            rows = []
            folders = set()
            for i in range(count):
                sid = sources[i % 4]
                course = (i // 4) // 50
                folder = f'课程{course:05}/章节{(i//4)%5}'
                name = f'视频{i:06}.mp4'
                rows.append((i+1, sid, f'{folder}/{name}', name, 512*1024*1024,
                             f'内容摘要 {i}，用于性能测试', '在学' if i % 3 == 0 else '未学'))
                folders.update([(sid,folder.split('/')[0]), (sid,folder)])
            with store.db:
                store.db.executemany('INSERT INTO videos(id,source_id,relative_path,name,size,notes,state) VALUES(?,?,?,?,?,?,?)',rows)
                store.db.executemany('INSERT INTO directories(source_id,relative_path) VALUES(?,?)',sorted(folders))
                store.db.executemany('INSERT INTO tags(video_id,tag) VALUES(?,?)',
                                     [(i+1, f'标签{i%12}') for i in range(count)])
                store.db.executemany('INSERT INTO favorites(video_id) VALUES(?)',[(i+1,) for i in range(0,count,10)])
            pixels = bytearray()
            for y in range(144):
                for x in range(256):
                    pixels.extend((x, y, (x+y)%256, 255))
            frame = png(256,144,pixels)
            with store.db:
                store.db.executemany('INSERT INTO thumbnails(video_id,image,size,modified,relative_path) VALUES(?,?,?,?,?)',
                                     [(r[0],frame,r[4],0,r[2]) for r in rows[:512]])
            del rows
            root = tk.Tk()
            root.attributes('-alpha',0)
            root.geometry('1400x820+0+0')
            errors = []
            root.report_callback_exception = lambda *args: errors.append(str(args[1]))
            timings = {}
            def measure(name, action, repetitions=3):
                values = []
                for _ in range(repetitions):
                    started = time.perf_counter()
                    action()
                    root.update()
                    values.append(round((time.perf_counter()-started)*1000,1))
                timings[name] = {'median_ms':statistics.median(values),'samples_ms':values}
            started = time.perf_counter()
            app = Application(root,store)
            root.geometry('1400x820+0+0')
            root.update()
            timings['startup'] = {'median_ms':round((time.perf_counter()-started)*1000,1)}
            measure('all_videos_refresh',app.refresh_videos)
            def search():
                app.search_var.set('视频000')
                app.run_search()
            measure('search_1000_matches',search)
            app.search_var.set('')
            app.run_search()
            app.navigate(f'source:{sources[0]}')
            measure('source_root_refresh',app.refresh_videos)
            app.navigate(f'folder:{sources[0]}:课程00000/章节0')
            measure('leaf_folder_refresh',app.refresh_videos)
            app.navigate('favorites')
            measure('favorites_root_refresh',app.refresh_videos)
            measure('full_navigation_refresh',app.refresh_all)
            if errors:
                raise RuntimeError(errors)
            return dict(videos=count, sources=4, folders=len(folders), favorites=(count+9)//10,
                        cached_covers=min(count,512), database_mb=round(store.path.stat().st_size/1048576,2),
                        timings=timings)
        finally:
            if root is not None:
                root.destroy()
            store.close()
            gc.collect()


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--counts',type=int,nargs='+',default=[5000,20000,50000])
    parser.add_argument('--output',default='docs/benchmark-catalog.json')
    args=parser.parse_args()
    report={'platform':platform.platform(),'python':platform.python_version(),
            'method':'Synthetic local SQLite; four nonexistent source roots; 10% favorites; 512 generated covers; median of three warm UI refreshes. Startup measured once. No real video decoding or disk scanning.',
            'results':[]}
    for count in args.counts:
        result=benchmark(count)
        report['results'].append(result)
        print(json.dumps(result,ensure_ascii=False),flush=True)
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
