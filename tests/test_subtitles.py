"""Tests for offline real-time subtitles: codec, Schema v12 cache, FFmpeg PCM pipe, backends, and SubtitleService."""
import hashlib
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import zlib

from unittest.mock import patch
import http.client
import json

from xueji.scanner import ScanEntry
from xueji.store import Store
from xueji.subtitle_backends import (
    LlamaServerTranslator,
    MockAsrBackend,
    MockTranslator,
    OpenAICompatTranslator,
    _is_already_chinese,
    _parse_translation_response,
    detect_hardware,
    extract_audio_pcm,
    merge_subtitle_config,
)
from xueji.subtitle_codec import (
    MAX_SUBTITLE_RAW_BYTES,
    decode_subtitle_payload,
    encode_subtitle_payload,
    export_srt,
    export_vtt,
    find_cue_at,
    format_ass_overlay,
    merge_coverage,
    merge_cues,
    next_uncovered_start,
)
from xueji.subtitles import SubtitleService
from xueji.thumbnails import find_ffmpeg


class SubtitleCodecAndStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.src = self.base / 'media'
        self.src.mkdir()
        self.clip = self.src / 'lesson.mp4'
        subprocess.run(
            [
                str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error',
                '-f', 'lavfi', '-i', 'testsrc=size=160x90:rate=10',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000',
                '-t', '6', '-c:v', 'mpeg4', '-c:a', 'aac', '-shortest', str(self.clip),
            ],
            check=True,
            capture_output=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        self.orig_fp = (hashlib.sha256(self.clip.read_bytes()).digest(), self.clip.stat().st_mtime_ns)
        self.db_path = self.base / 'library.sqlite3'
        self.store = Store(self.db_path)
        self.sid = self.store.add_source('测试盘', str(self.src))
        st = self.clip.stat()
        self.store.apply_scan(self.sid, [ScanEntry('lesson.mp4', st.st_size, st.st_mtime, 6.0, 160, 90)])
        self.video = self.store.videos()[0]
        self.vid = self.video['id']

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_codec_roundtrip_zip_bomb_guard_intervals_and_formatters(self):
        doc = {
            'v': 1,
            'detected_lang': 'en',
            'asr_model': 'mock-asr',
            'trans_model': 'mock-tr',
            'coverage': [[0.0, 5.0], [4.9, 10.0], [15.0, 20.0]],
            'cues': [
                {'s': 1.0, 'e': 3.5, 'o': 'Hello world', 't': '你好世界'},
                {'s': 4.0, 'e': 6.0, 'o': 'Second line', 't': '第二句'},
            ],
        }
        blob = encode_subtitle_payload(doc)
        decoded = decode_subtitle_payload(blob)
        self.assertEqual(decoded['coverage'], [[0.0, 10.0], [15.0, 20.0]])
        self.assertEqual(len(decoded['cues']), 2)

        # Zip-bomb oversized compressed payload must be rejected
        bomb = zlib.compress(b'A' * (MAX_SUBTITLE_RAW_BYTES + 1024))
        with self.assertRaises(ValueError):
            decode_subtitle_payload(bomb)
        with self.assertRaises(ValueError):
            decode_subtitle_payload(b'not-zlib')

        # Coverage & binary search
        self.assertEqual(next_uncovered_start([[0.0, 10.0], [15.0, 20.0]], 0.0, 25.0), 10.0)
        self.assertEqual(next_uncovered_start([[0.0, 10.0], [15.0, 20.0]], 15.0, 25.0), 20.0)
        self.assertIsNone(next_uncovered_start([[0.0, 25.0]], 0.0, 25.0))
        self.assertEqual(find_cue_at(decoded['cues'], 2.2)['t'], '你好世界')
        self.assertIsNone(find_cue_at(decoded['cues'], 3.7))

        # Dedup merge preserves translation
        merged = merge_cues(
            [{'s': 1.0, 'e': 3.5, 'o': 'Hello world', 't': '你好世界'}],
            [{'s': 1.1, 'e': 3.4, 'o': 'Hello world', 't': ''}],
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]['t'], '你好世界')

        # SRT / VTT / ASS formatting
        srt = export_srt(decoded['cues'], mode='bilingual')
        self.assertIn('00:00:01,000 --> 00:00:03,500', srt)
        self.assertIn('你好世界\nHello world', srt)
        vtt = export_vtt(decoded['cues'], mode='translated')
        self.assertTrue(vtt.startswith('WEBVTT'))
        self.assertNotIn('Hello world', vtt)
        ass = format_ass_overlay(decoded['cues'][0], mode='bilingual')
        self.assertIn('你好世界', ass)
        self.assertIn('Hello world', ass)
        self.assertEqual(format_ass_overlay(decoded['cues'][0], mode='off'), '')

    def test_store_v12_cache_relink_backup_restore_and_zip_bomb_rejection(self):
        doc = {
            'v': 1, 'detected_lang': 'ja',
            'coverage': [[0.0, 6.0]],
            'cues': [{'s': 0.5, 'e': 2.5, 'o': 'こんにちは', 't': '你好'}],
        }
        self.assertTrue(self.store.save_subtitle_cache(self.video, doc, complete=True))
        cached = self.store.subtitle_cache(self.vid)
        self.assertIsNotNone(cached)
        self.assertTrue(cached['complete'])
        self.assertEqual(cached['cues'][0]['t'], '你好')
        self.assertEqual(self.store.subtitle_video_ids([self.vid]), {self.vid})
        stats = self.store.subtitle_cache_stats()
        self.assertEqual(stats['entries'], 1)
        self.assertEqual(stats['complete_entries'], 1)

        # Backup and restore preserves subtitles cleanly
        bk = self.base / 'with_subs.xueji'
        self.store.backup(bk)
        self.store.delete_subtitle_cache(self.vid)
        self.assertIsNone(self.store.subtitle_cache(self.vid))
        self.store.restore(bk)
        self.assertEqual(self.store.subtitle_cache(self.vid)['cues'][0]['t'], '你好')

        # Corrupted subtitle blob in backup is rejected before touching live DB
        bad_bk = self.base / 'bad_sub.xueji'
        self.store.backup(bad_bk)
        conn = sqlite3.connect(bad_bk)
        try:
            conn.execute('UPDATE subtitles SET payload=?', (b'corrupted',))
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(ValueError):
            self.store.restore(bad_bk)
        self.assertEqual(self.store.subtitle_cache(self.vid)['cues'][0]['t'], '你好')

        # Relinking preserves subtitle relative_path
        self.store.relink_video(self.vid, 'sub/renamed.mp4')
        self.assertIsNotNone(self.store.subtitle_cache(self.vid))

    def test_backends_helpers_security_and_real_ffmpeg_pcm_readonly(self):
        cfg = merge_subtitle_config({'enabled': True, 'idle_unload_sec': 99999, 'style': {'font_size': 200}})
        self.assertEqual(cfg['idle_unload_sec'], 3600)
        self.assertEqual(cfg['style']['font_size'], 64)

        hw = detect_hardware(cfg)
        self.assertIn(hw['recommended_device'], ('cuda', 'cpu'))
        self.assertGreaterEqual(hw['cpu_count'], 1)

        self.assertTrue(_is_already_chinese('这是一段纯中文语音内容'))
        self.assertFalse(_is_already_chinese('こんにちは世界'))
        self.assertFalse(_is_already_chinese('Hello world today'))

        parsed = _parse_translation_response('```json\n{"items":[{"i":0,"t":"你好"},{"i":1,"t":"再见"}]}\n```', 2)
        self.assertEqual(parsed, ['你好', '再见'])

        # Remote OpenAI endpoint blocked unless allow_remote=True
        tr = OpenAICompatTranslator('https://api.example.com/v1', allow_remote=False)
        with self.assertRaises(ValueError):
            tr.translate_batch(['Hello'])

        # Real FFmpeg in-memory PCM extraction keeps original MP4 byte-identical
        pcm = extract_audio_pcm(self.clip, 0.0, 2.0, sample_rate=16000)
        self.assertGreater(len(pcm), 16000)  # >0.5s of 16kHz s16le mono
        after_fp = (hashlib.sha256(self.clip.read_bytes()).digest(), self.clip.stat().st_mtime_ns)
        self.assertEqual(self.orig_fp, after_fp)
        self.assertEqual([p.name for p in self.src.iterdir()], ['lesson.mp4'])

    def test_subtitle_service_disabled_live_seek_cache_mobile_gate_and_pregen(self):
        asr = MockAsrBackend(delay_sec=0.02)
        tr = MockTranslator(delay_sec=0.01)
        events = []
        done_ev = threading.Event()

        def on_live(ev):
            events.append(ev)
            if ev.get('complete'):
                done_ev.set()

        svc = SubtitleService(
            self.db_path,
            asr_factory=lambda _cfg: asr,
            translator_factory=lambda _cfg: tr,
            on_live_event=on_live,
        )
        try:
            # Disabled by default -> refused, zero models loaded
            self.assertFalse(svc.get_config()['enabled'])
            with self.assertRaises(PermissionError):
                svc.start_live(self.vid)
            self.assertFalse(asr.is_loaded)

            # Enable desktop only -> mobile blocked
            svc.save_config({'enabled': True, 'allow_mobile': False})
            with self.assertRaises(PermissionError):
                svc.start_live(self.vid, owner='mobile', require_mobile_permission=True)

            # Start live session -> runs FFmpeg + MockASR + MockTranslator, persists complete cache
            svc.start_live(self.vid, position=0.0, display_mode='bilingual')
            self.assertTrue(done_ev.wait(timeout=10.0), f'Live session did not finish: {events}')
            res = svc.get_cues(self.vid, since=0)
            self.assertTrue(res['complete'])
            self.assertGreater(len(res['cues']), 0)
            self.assertTrue(res['cues'][0]['t'].startswith('[译]'))

            # Export SRT & VTT
            srt_text = svc.export_text(self.vid, fmt='srt', mode='bilingual')
            self.assertIn('[译]', srt_text)
            vtt_text = svc.export_text(self.vid, fmt='vtt', mode='original')
            self.assertTrue(vtt_text.startswith('WEBVTT'))

            # Unload models -> both unloaded
            svc.unload_models()
            self.assertFalse(asr.is_loaded)
            self.assertFalse(tr.is_loaded)

            # Turning enabled=False still serves already-complete local cache with ZERO inference!
            calls_before = len(asr.calls)
            svc.save_config({'enabled': False})
            cached_res = svc.start_live(self.vid, position=0.0, require_mobile_permission=True)
            self.assertTrue(cached_res['complete'])
            self.assertEqual(len(asr.calls), calls_before)

            # Clear cache & test background pregen
            svc.clear_cache(self.vid)
            svc.save_config({'enabled': True})
            pregen_done = threading.Event()
            svc.on_pregen_event = lambda st: pregen_done.set() if not st.get('running') else None
            svc.start_pregen([self.vid])
            self.assertTrue(pregen_done.wait(timeout=10.0))
            st_pg = svc.pregen_status()
            self.assertFalse(st_pg['running'])
            self.assertEqual(st_pg['done'], 1)
            self.assertEqual(st_pg['errors'], [])
            self.assertTrue(self.store.subtitle_cache(self.vid)['complete'])

            # Original clip never modified
            after_fp = (hashlib.sha256(self.clip.read_bytes()).digest(), self.clip.stat().st_mtime_ns)
            self.assertEqual(self.orig_fp, after_fp)
        finally:
            svc.shutdown()

    def test_live_seek_preemption_and_edge_clipping_guard(self):
        # Create a 20s clip so seek jumps far ahead of the initial quick-start window
        long_clip = self.src / 'long_lesson.mp4'
        subprocess.run(
            [
                str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error',
                '-f', 'lavfi', '-i', 'testsrc=size=160x90:rate=5',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000',
                '-t', '20', '-c:v', 'mpeg4', '-c:a', 'aac', '-shortest', str(long_clip),
            ],
            check=True,
            capture_output=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        st_l = long_clip.stat()
        self.store.apply_scan(self.sid, [
            ScanEntry('lesson.mp4', self.clip.stat().st_size, self.clip.stat().st_mtime, 6.0, 160, 90),
            ScanEntry('long_lesson.mp4', st_l.st_size, st_l.st_mtime, 20.0, 160, 90),
        ])
        long_vid = {v['name']: v['id'] for v in self.store.videos()}['long_lesson.mp4']

        # Custom ASR that emits one cue inside the window and one cue clipped right at window end
        first_window_started = threading.Event()

        def boundary_segments(offset_sec, dur, _pcm):
            first_window_started.set()
            if dur <= 0.1:
                return []
            return [
                {'s': round(offset_sec + 0.5, 3), 'e': round(offset_sec + min(2.0, dur), 3), 'o': f'Cue at {offset_sec:.1f}s'},
                {'s': round(offset_sec + max(0.2, dur - 0.8), 3), 'e': round(offset_sec + dur - 0.05, 3), 'o': 'Edge clipped'},
            ]

        asr = MockAsrBackend(delay_sec=0.01, segments_fn=boundary_segments)
        tr = MockTranslator(delay_sec=0.0)
        svc = SubtitleService(
            self.db_path,
            asr_factory=lambda _cfg: asr,
            translator_factory=lambda _cfg: tr,
        )
        try:
            svc.save_config({'enabled': True})
            # 1. Verify _process_window drops edge-clipped cue when not EOF, but keeps it when EOF
            cfg = svc.get_config()
            _lang, cues_mid, _cov_end, eof_mid = svc._process_window(
                long_clip, 0.0, 8.0,
                source_lang='auto', target_lang='zh-CN', need_translate=False,
                cfg=cfg, cancel_event=threading.Event(), history=[],
            )
            self.assertFalse(eof_mid)
            self.assertEqual([c['o'] for c in cues_mid], ['Cue at 0.0s'])

            _lang2, cues_end, _cov_end2, eof_end = svc._process_window(
                long_clip, 16.0, 10.0,
                source_lang='auto', target_lang='zh-CN', need_translate=False,
                cfg=cfg, cancel_event=threading.Event(), history=[],
            )
            self.assertTrue(eof_end)
            self.assertIn('Edge clipped', [c['o'] for c in cues_end])

            # 2. Verify seek_live jumps cursor to ~15s and generates cues near 15s
            svc.start_live(long_vid, position=0.0)
            self.assertTrue(first_window_started.wait(timeout=5.0))
            seek_res = svc.seek_live(long_vid, 15.0)
            self.assertTrue(seek_res['ok'])
            deadline = time.monotonic() + 8.0
            got_near_15 = False
            while time.monotonic() < deadline:
                snap = svc.get_cues(long_vid, since=0, position=15.0)
                if any(c['s'] >= 14.0 for c in (snap.get('cues') or [])):
                    got_near_15 = True
                    break
                time.sleep(0.05)
            self.assertTrue(got_near_15, f'Expected cues near 15s after seek, calls={asr.calls}')
            svc.stop_live()
        finally:
            svc.shutdown()

    def test_llama_server_error_handling_and_openai_batch_and_fallback(self):
        # Missing llama-server.exe and missing GGUF report clear actionable FileNotFoundError
        empty_models = self.base / 'empty_models'
        empty_models.mkdir()
        missing_exe = LlamaServerTranslator({
            'model_dir': str(empty_models),
            'translator': {'backend': 'llama_server', 'model_path': str(empty_models / 'missing.gguf')},
        })
        with patch('xueji.subtitle_backends.find_llama_server', return_value=None):
            with self.assertRaises(FileNotFoundError) as ctx_exe:
                missing_exe.translate_batch(['Hello'])
        self.assertIn('llama-server', str(ctx_exe.exception))

        fake_exe = empty_models / 'llama-server.exe'
        fake_exe.write_bytes(b'stub')
        missing_gguf = LlamaServerTranslator({
            'model_dir': str(empty_models),
            'translator': {'backend': 'llama_server', 'model_path': str(empty_models / 'missing.gguf')},
        })
        with patch('xueji.subtitle_backends.find_llama_server', return_value=fake_exe):
            with self.assertRaises(FileNotFoundError) as ctx_gguf:
                missing_gguf.translate_batch(['Hello'])
        self.assertIn('GGUF', str(ctx_gguf.exception))

        # OpenAICompatTranslator: batch JSON success + skips already-Chinese lines
        responses = []
        sent_bodies = []

        class _FakeConn:
            def __init__(self, _host, _port, timeout=25.0):
                pass

            def request(self, _method, _path, body=None, headers=None):
                sent_bodies.append(json.loads(body.decode('utf-8')))

            def getresponse(self):
                payload = responses.pop(0)
                raw = json.dumps(payload).encode('utf-8')
                return type('R', (), {'status': 200, 'read': lambda self: raw})()

            def close(self):
                pass

        tr = OpenAICompatTranslator('http://127.0.0.1:11434/v1', model='qwen2.5:7b')
        responses.append({'choices': [{'message': {'content': '{"items":[{"i":0,"t":"你好世界"}]}'}}]})
        with patch.object(http.client, 'HTTPConnection', _FakeConn):
            out = tr.translate_batch(['Hello world', '这本身就是一句中文'])
        self.assertEqual(out, ['你好世界', ''])
        self.assertEqual(len(sent_bodies), 1)

        # OpenAICompatTranslator: malformed batch JSON falls back to per-line translation
        sent_bodies.clear()
        responses.extend([
            {'choices': [{'message': {'content': 'not valid json at all'}}]},
            {'choices': [{'message': {'content': '{"items":[{"i":0,"t":"第一句译文"}]}'}}]},
            {'choices': [{'message': {'content': '{"items":[{"i":0,"t":"第二句译文"}]}'}}]},
        ])
        with patch.object(http.client, 'HTTPConnection', _FakeConn):
            out2 = tr.translate_batch(['First line', 'Second line'])
        self.assertEqual(out2, ['第一句译文', '第二句译文'])
        self.assertEqual(len(sent_bodies), 3)


if __name__ == '__main__':
    unittest.main()
