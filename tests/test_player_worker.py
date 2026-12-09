"""Tests for xueji/player_worker.py (_WorkerApp adapter + real --player-worker IPC lifecycle)."""
from pathlib import Path
import tempfile
import threading
import tkinter as tk
import unittest
from unittest.mock import patch

from tools.make_icon import png
from xueji import player_worker
from xueji.prefs import load_prefs, save_prefs
from xueji.scanner import ScanEntry
from xueji.store import Store
from xueji.web_desktop import PlayerClient


def _sample_png(r):
    return png(256, 144, bytes([r, 90, 180, 255]) * (256 * 144))


class PlayerWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.src = self.base / 'media'
        self.src.mkdir()
        self.db_path = self.base / 'library.sqlite3'
        store = Store(self.db_path)
        try:
            sid = store.add_source('盘1', str(self.src))
            entries = [ScanEntry(f'v{i}.mp4', 100 + i, 10.0, 60.0, 640, 360) for i in range(4)]
            store.apply_scan(sid, entries)
            self.vids = [v['id'] for v in store.videos()]
            for i, v in enumerate(store.videos()):
                store.set_thumbnail(v, _sample_png(20 + i * 40))
        finally:
            store.close()

    def tearDown(self):
        self.temp.cleanup()

    def test_worker_app_atomic_prefs_recent_played_and_lru_eviction(self):
        root = tk.Tk()
        root.withdraw()
        store = Store(self.db_path, initialize_schema=False)
        emitted = []
        try:
            save_prefs(store, {'theme': 'dark', 'player_volume': 55})
            app = player_worker._WorkerApp(root, store, emitted.append)
            self.assertEqual(app.prefs.get('theme'), 'dark')

            app.prefs['player_volume'] = 80
            app.prefs['player_speed'] = 1.5
            app.save_prefs()
            reloaded = load_prefs(self.db_path)
            # Must preserve unrelated keys like theme!
            self.assertEqual(reloaded.get('theme'), 'dark')
            self.assertEqual(reloaded.get('player_volume'), 80)
            self.assertEqual(reloaded.get('player_speed'), 1.5)

            app.record_video_open(self.vids[0])
            self.assertEqual(store.video(self.vids[0])['opens'], 1)
            self.assertEqual(load_prefs(self.db_path).get('recent_played', [])[0], self.vids[0])

            # Test LRU eviction cap
            with patch.object(player_worker, '_MAX_IMAGE_CACHE', 2):
                img0 = app.cached_image(self.vids[0])
                img1 = app.cached_image(self.vids[1])
                self.assertIsNotNone(img0)
                self.assertIsNotNone(img1)
                # Touch vids[0] so vids[1] becomes least recently used
                self.assertIs(app.cached_image(self.vids[0]), img0)
                app.cached_image(self.vids[2])
                self.assertEqual(list(app._images.keys()), [self.vids[0], self.vids[2]])
        finally:
            store.close(checkpoint=False)
            root.destroy()

    def test_player_client_subprocess_ready_close_and_crash_recovery(self):
        ready_events = []
        ready_ev = threading.Event()

        def on_event(ev):
            if isinstance(ev, dict) and ev.get('event') == 'ready':
                ready_events.append(ev)
                ready_ev.set()

        client = PlayerClient(self.db_path, on_event=on_event)
        try:
            client._ensure_started()
            self.assertTrue(ready_ev.wait(timeout=10.0), 'Worker did not emit ready')
            client.close_window(wait=True, timeout=3.0)
            self.assertTrue(client._closed_ack.is_set())

            # Simulate worker crash and verify automatic respawn on next command
            first_pid = client._proc.pid
            ready_ev.clear()
            client._proc.kill()
            client._proc.wait(timeout=5.0)
            client._send({'cmd': 'close'})
            self.assertTrue(ready_ev.wait(timeout=10.0), 'Worker did not respawn after crash')
            self.assertNotEqual(client._proc.pid, first_pid)
        finally:
            client.shutdown()


if __name__ == '__main__':
    unittest.main()
