"""Single-instance SubtitleService: rolling lookahead scheduler, incremental cache, pregen, and idle VRAM unload."""
from pathlib import Path
import threading
import time

from .paths import resolve_video
from .prefs import load_prefs, save_prefs
from .store import Store
from .subtitle_backends import (
    SubtitleCancelled,
    create_asr_backend,
    create_translator_backend,
    detect_hardware,
    extract_audio_pcm,
    merge_subtitle_config,
)
from .subtitle_codec import (
    DISPLAY_MODES,
    export_srt,
    export_vtt,
    merge_coverage,
    merge_cues,
    next_uncovered_start,
)

_QUICK_START_WIN = 8.0
_STEADY_WIN = 14.0
_LOOKAHEAD_CAP = 30.0
_EDGE_CLIP_GUARD = 0.45
_HEARTBEAT_EXPIRE_SEC = 35.0
_CACHE_FLUSH_INTERVAL = 12.0


class _LiveSession:
    """In-memory state of the single active live subtitle session."""

    def __init__(self, gen, video, *, source_lang, target_lang, display_mode, position, duration, doc, complete):
        self.gen = gen
        self.video = dict(video)
        self.video_id = int(video['id'])
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.display_mode = display_mode
        self.play_pos = max(0.0, float(position))
        self.duration = max(0.0, float(duration))
        self.cues = list(doc.get('cues') or [])
        self.coverage = list(doc.get('coverage') or [])
        self.detected_lang = str(doc.get('detected_lang') or '')
        self.asr_model = str(doc.get('asr_model') or '')
        self.trans_model = str(doc.get('trans_model') or '')
        self.complete = bool(complete)
        self.seq = 1 if self.cues else 0
        self.status = 'ready' if self.complete else 'starting'
        self.error = ''
        self.dirty = False
        self.last_flush = time.monotonic()
        self.last_heartbeat = time.monotonic()
        self.seek_cursor = max(0.0, float(position) - 0.5)
        self.seek_requested = True
        self.quick_next = True
        self.cancel_ev = threading.Event()
        self.wake_ev = threading.Event()
        self.owner = 'pc'


class SubtitleService:
    """Centralized offline real-time subtitle + translation orchestrator shared by PC and LAN mobile clients."""

    def __init__(self, db_path, *, asr_factory=None, translator_factory=None,
                 audio_extractor=None, on_live_event=None, on_pregen_event=None):
        self.db_path = Path(db_path)
        self._asr_factory = asr_factory or create_asr_backend
        self._translator_factory = translator_factory or create_translator_backend
        self._audio_extractor = audio_extractor or extract_audio_pcm
        self.on_live_event = on_live_event
        self.on_pregen_event = on_pregen_event

        self._lock = threading.RLock()
        self._backend_lock = threading.Lock()
        self._asr = None
        self._translator = None
        self._backend_cfg_key = None
        self._last_used = 0.0

        self._live_gen = 0
        self._live = None
        self._live_thread = None

        self._pregen_lock = threading.Lock()
        self._pregen_cancel = threading.Event()
        self._pregen_pause = threading.Event()
        self._pregen_thread = None
        self._pregen_state = {'running': False}

        self._closed = threading.Event()
        self._watchdog = threading.Thread(target=self._idle_watchdog_loop, daemon=True)
        self._watchdog.start()

    # ── Configuration & Hardware ──────────────────────────────────────────────

    def get_config(self):
        prefs = load_prefs(self.db_path)
        return merge_subtitle_config(prefs.get('subtitles'))

    def save_config(self, updates):
        current = self.get_config()
        if isinstance(updates, dict):
            merged_raw = dict(current)
            for k, v in updates.items():
                if isinstance(v, dict) and isinstance(merged_raw.get(k), dict):
                    sub = dict(merged_raw[k])
                    sub.update(v)
                    merged_raw[k] = sub
                else:
                    merged_raw[k] = v
        else:
            merged_raw = current
        cfg = merge_subtitle_config(merged_raw)
        store = Store(self.db_path, initialize_schema=False)
        try:
            save_prefs(store, {'subtitles': cfg})
        finally:
            store.close(checkpoint=False)
        if not cfg['enabled']:
            self.stop_live()
            self.cancel_pregen()
            self.unload_models()
        else:
            # If backend configuration changed, unload stale backend instances lazily.
            new_key = self._config_key(cfg)
            with self._backend_lock:
                if self._backend_cfg_key is not None and self._backend_cfg_key != new_key:
                    self._unload_unlocked()
        return cfg

    @staticmethod
    def _config_key(cfg):
        return (
            cfg['device'],
            cfg['model_dir'],
            cfg['asr']['backend'],
            cfg['asr']['model'],
            cfg['asr']['compute_type'],
            cfg['translator']['backend'],
            cfg['translator']['model_path'],
            cfg['translator']['gpu_layers'],
            cfg['translator']['endpoint'],
            cfg['translator']['endpoint_model'],
            cfg['translator']['allow_remote_endpoint'],
        )

    def hardware_info(self):
        return detect_hardware(self.get_config())

    def status(self, video_id=None):
        cfg = self.get_config()
        with self._backend_lock:
            asr_loaded = bool(self._asr and self._asr.is_loaded)
            asr_label = self._asr.model_label if asr_loaded else ''
            tr_loaded = bool(self._translator and self._translator.is_loaded)
            tr_label = self._translator.model_label if tr_loaded else ''
        with self._lock:
            live = self._live
            live_info = None if live is None else {
                'video_id': live.video_id,
                'owner': live.owner,
                'status': live.status,
                'error': live.error,
                'complete': live.complete,
                'cue_count': len(live.cues),
                'detected_lang': live.detected_lang,
                'display_mode': live.display_mode,
            }
        with self._pregen_lock:
            pregen = dict(self._pregen_state)
        store = Store(self.db_path, initialize_schema=False)
        try:
            cache_stats = store.subtitle_cache_stats()
            video_cache = None
            if video_id is not None:
                cached = store.subtitle_cache_any(int(video_id), target_lang=cfg['target_lang'])
                if cached is not None:
                    video_cache = {
                        'cached': True,
                        'complete': cached['complete'],
                        'cue_count': len(cached['cues']),
                        'detected_lang': cached.get('detected_lang', ''),
                        'source_lang': cached['source_lang'],
                        'target_lang': cached['target_lang'],
                        'updated_at': cached['updated_at'],
                    }
                else:
                    video_cache = {'cached': False, 'complete': False, 'cue_count': 0}
        finally:
            store.close(checkpoint=False)
        return {
            'config': cfg,
            'asr_loaded': asr_loaded,
            'asr_label': asr_label,
            'translator_loaded': tr_loaded,
            'translator_label': tr_label,
            'live': live_info,
            'pregen': pregen,
            'cache_stats': cache_stats,
            'video_cache': video_cache,
        }

    # ── Backend Lifecycle & Idle Unload ───────────────────────────────────────

    def _get_backends(self, cfg, *, need_translator=True):
        key = self._config_key(cfg)
        with self._backend_lock:
            if self._backend_cfg_key != key:
                self._unload_unlocked()
                self._backend_cfg_key = key
            if self._asr is None:
                self._asr = self._asr_factory(cfg)
            tr = None
            if need_translator and cfg['translator']['backend'] != 'none':
                if self._translator is None:
                    self._translator = self._translator_factory(cfg)
                tr = self._translator
            self._last_used = time.monotonic()
            return self._asr, tr

    def _unload_unlocked(self):
        if self._asr is not None:
            try:
                self._asr.unload()
            except Exception:
                pass
            self._asr = None
        if self._translator is not None:
            try:
                if hasattr(self._translator, 'close'):
                    self._translator.close()
                else:
                    self._translator.unload()
            except Exception:
                pass
            self._translator = None
        self._backend_cfg_key = None

    def unload_models(self):
        with self._backend_lock:
            self._unload_unlocked()
        return {'ok': True}

    def _idle_watchdog_loop(self):
        while not self._closed.wait(timeout=10.0):
            try:
                # Auto-expire abandoned live sessions whose client stopped polling/heartbeating.
                now = time.monotonic()
                stale_gen = None
                with self._lock:
                    if (self._live is not None
                            and not self._live.complete
                            and now - self._live.last_heartbeat > _HEARTBEAT_EXPIRE_SEC):
                        stale_gen = self._live.gen
                if stale_gen is not None:
                    self.stop_live(gen=stale_gen)

                cfg = self.get_config()
                idle_sec = cfg['idle_unload_sec']
                if idle_sec <= 0:
                    continue
                with self._lock:
                    live_running = self._live is not None and self._live.status in ('starting', 'running')
                with self._pregen_lock:
                    pregen_running = bool(self._pregen_state.get('running'))
                if live_running or pregen_running:
                    continue
                with self._backend_lock:
                    loaded = (self._asr is not None) or (self._translator is not None)
                    if loaded and self._last_used > 0 and (now - self._last_used) >= idle_sec:
                        self._unload_unlocked()
            except Exception:
                pass

    # ── Cache Helpers & Export ────────────────────────────────────────────────

    def _open_store(self):
        return Store(self.db_path, initialize_schema=False)

    def _flush_session(self, session):
        if not session.dirty:
            return
        doc = {
            'v': 1,
            'detected_lang': session.detected_lang,
            'asr_model': session.asr_model,
            'trans_model': session.trans_model,
            'coverage': session.coverage,
            'cues': session.cues,
        }
        store = self._open_store()
        try:
            store.save_subtitle_cache(
                session.video,
                doc,
                source_lang=session.source_lang,
                target_lang=session.target_lang,
                complete=session.complete,
            )
            session.dirty = False
            session.last_flush = time.monotonic()
        except Exception:
            pass
        finally:
            store.close(checkpoint=False)

    def export_text(self, video_id, *, fmt='srt', mode='bilingual', source_lang=None, target_lang=None):
        cfg = self.get_config()
        tgt = target_lang or cfg['target_lang']
        store = self._open_store()
        try:
            if source_lang:
                cached = store.subtitle_cache(int(video_id), source_lang=source_lang, target_lang=tgt)
            else:
                cached = store.subtitle_cache_any(int(video_id), target_lang=tgt)
            if cached is None:
                # Check if active live session holds in-memory cues not yet flushed
                with self._lock:
                    if self._live is not None and self._live.video_id == int(video_id) and self._live.cues:
                        cues = list(self._live.cues)
                    else:
                        cues = None
                if cues is None:
                    raise ValueError('该视频暂无已生成的字幕缓存。')
            else:
                cues = cached['cues']
        finally:
            store.close(checkpoint=False)
        use_mode = mode if mode in DISPLAY_MODES else 'bilingual'
        if str(fmt).lower() == 'vtt':
            return export_vtt(cues, mode=use_mode)
        return export_srt(cues, mode=use_mode)

    def clear_cache(self, video_id=None):
        store = self._open_store()
        try:
            deleted = store.delete_subtitle_cache(video_id)
            stats = store.subtitle_cache_stats()
        finally:
            store.close(checkpoint=False)
        return {'deleted': deleted, 'cache_stats': stats}

    # ── Live Streaming Session ────────────────────────────────────────────────

    def _emit_live(self, payload):
        if self.on_live_event:
            try:
                self.on_live_event(payload)
            except Exception:
                pass

    def start_live(self, video_id, *, position=0.0, source_lang=None, target_lang=None,
                   display_mode=None, owner='pc', require_mobile_permission=False):
        cfg = self.get_config()
        vid = int(video_id)
        src_lang = str(source_lang or cfg['source_lang'] or 'auto').strip()[:32] or 'auto'
        tgt_lang = str(target_lang or cfg['target_lang'] or 'zh-CN').strip()[:32] or 'zh-CN'
        mode = display_mode if display_mode in DISPLAY_MODES else cfg['display_mode']

        store = self._open_store()
        try:
            video = store.video(vid)
            cached = store.subtitle_cache(vid, source_lang=src_lang, target_lang=tgt_lang)
            if cached is None and src_lang == 'auto':
                cached = store.subtitle_cache_any(vid, target_lang=tgt_lang)
            duration = float(video.get('duration') or 0.0)
        finally:
            store.close(checkpoint=False)

        # Even if AI inference is disabled, serve an already-complete local cache cleanly!
        if cached is not None and cached.get('complete'):
            with self._lock:
                self._stop_live_unlocked()
                self._live_gen += 1
                session = _LiveSession(
                    self._live_gen, video,
                    source_lang=cached['source_lang'], target_lang=cached['target_lang'],
                    display_mode=mode, position=position, duration=duration,
                    doc=cached, complete=True,
                )
                session.owner = owner
                session.status = 'ready'
                self._live = session
            self._emit_live({
                'cmd': 'sub_reset',
                'video_id': vid,
                'cues': list(session.cues),
                'complete': True,
                'status': 'ready',
                'detected_lang': session.detected_lang,
                'seq': session.seq,
            })
            return self.get_cues(vid, since=0, position=position)

        if not cfg['enabled']:
            raise PermissionError('AI 实时字幕功能未开启，请先在桌面端「设置 → AI 实时字幕」中启用。')
        if require_mobile_permission and not cfg['allow_mobile']:
            raise PermissionError('电脑端未开启「允许手机触发实时字幕」权限。')

        # Verify source file exists (read-only) before launching worker
        target_path = resolve_video(video['root'], video['relative_path'])
        if not target_path.is_file():
            raise ValueError('原视频文件当前离线或不可访问，无法实时提取音频。')
        if duration <= 0:
            duration = 36000.0  # Will stop automatically when FFmpeg returns empty PCM

        doc = cached if cached is not None else {'v': 1, 'coverage': [], 'cues': []}
        with self._lock:
            self._stop_live_unlocked()
            self._live_gen += 1
            session = _LiveSession(
                self._live_gen, video,
                source_lang=src_lang, target_lang=tgt_lang,
                display_mode=mode, position=position, duration=duration,
                doc=doc, complete=False,
            )
            session.owner = owner
            self._live = session
            self._pregen_pause.set()
            t = threading.Thread(
                target=self._live_worker_loop,
                args=(session, target_path, cfg),
                daemon=True,
            )
            self._live_thread = t
            t.start()

        self._emit_live({
            'cmd': 'sub_reset',
            'video_id': vid,
            'cues': list(session.cues),
            'complete': False,
            'status': 'starting',
            'detected_lang': session.detected_lang,
            'seq': session.seq,
        })
        return self.get_cues(vid, since=0, position=position)

    def seek_live(self, video_id, position):
        with self._lock:
            live = self._live
            if live is None or live.video_id != int(video_id):
                return {'ok': False}
            pos = max(0.0, float(position))
            live.play_pos = pos
            live.last_heartbeat = time.monotonic()
            if not live.complete:
                live.seek_cursor = max(0.0, pos - 0.5)
                live.seek_requested = True
                live.quick_next = True
                live.cancel_ev.set()
                live.wake_ev.set()
            return {'ok': True, 'seq': live.seq}

    def heartbeat_live(self, video_id, position):
        with self._lock:
            live = self._live
            if live is None or live.video_id != int(video_id):
                return {'ok': False}
            live.play_pos = max(0.0, float(position))
            live.last_heartbeat = time.monotonic()
            live.wake_ev.set()
            return {'ok': True, 'seq': live.seq, 'status': live.status}

    def get_cues(self, video_id, *, since=0, position=None):
        vid = int(video_id)
        with self._lock:
            live = self._live
            if live is not None and live.video_id == vid:
                live.last_heartbeat = time.monotonic()
                if position is not None:
                    live.play_pos = max(0.0, float(position))
                    live.wake_ev.set()
                changed = live.seq > int(since or 0)
                return {
                    'video_id': vid,
                    'active': True,
                    'status': live.status,
                    'error': live.error,
                    'complete': live.complete,
                    'detected_lang': live.detected_lang,
                    'seq': live.seq,
                    'cues': list(live.cues) if changed or int(since or 0) == 0 else None,
                    'coverage': list(live.coverage),
                }
        # Fallback to persisted cache if no active live session
        cfg = self.get_config()
        store = self._open_store()
        try:
            cached = store.subtitle_cache_any(vid, target_lang=cfg['target_lang'])
        finally:
            store.close(checkpoint=False)
        if cached is not None:
            return {
                'video_id': vid,
                'active': False,
                'status': 'ready' if cached['complete'] else 'cached',
                'error': '',
                'complete': cached['complete'],
                'detected_lang': cached.get('detected_lang', ''),
                'seq': 1,
                'cues': cached['cues'] if int(since or 0) == 0 else None,
                'coverage': cached['coverage'],
            }
        return {
            'video_id': vid,
            'active': False,
            'status': 'idle',
            'error': '',
            'complete': False,
            'detected_lang': '',
            'seq': 0,
            'cues': [],
            'coverage': [],
        }

    def _stop_live_unlocked(self):
        old = self._live
        if old is not None:
            old.cancel_ev.set()
            old.wake_ev.set()
            self._live = None
            self._pregen_pause.clear()
        return old

    def stop_live(self, *, gen=None):
        with self._lock:
            if gen is not None and (self._live is None or self._live.gen != gen):
                return {'ok': True}
            old = self._stop_live_unlocked()
            t = self._live_thread
            self._live_thread = None
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.5)
        if old is not None:
            self._flush_session(old)
        return {'ok': True}

    def _process_window(self, video_path, cursor, win_len, *, source_lang, target_lang,
                        need_translate, cfg, cancel_event, history):
        """Extract PCM, transcribe, clip trailing partial boundary, and translate one audio window."""
        pcm = self._audio_extractor(
            video_path, cursor, win_len, sample_rate=16000, cancel_event=cancel_event
        )
        actual_dur = len(pcm) / float(16000 * 2) if pcm else 0.0
        if actual_dur < 0.15:
            return '', [], cursor + win_len, True  # EOF reached

        asr, translator = self._get_backends(cfg, need_translator=need_translate)
        detected, segs = asr.transcribe_chunk(
            pcm,
            sample_rate=16000,
            offset_sec=cursor,
            source_lang=source_lang,
            vad_filter=cfg['asr']['vad_filter'],
            cancel_event=cancel_event,
        )
        win_end = cursor + actual_dur
        eof = actual_dur < (win_len - 0.5)

        # Adaptive boundary guard: drop trailing clipped segment near window right edge so next window captures it cleanly.
        next_cursor = win_end if eof else max(cursor + 1.0, win_end - 0.5)
        if not eof and len(segs) >= 2 and (win_end - segs[-1]['e']) < _EDGE_CLIP_GUARD:
            clipped = segs.pop()
            next_cursor = max(cursor + 1.0, clipped['s'])
        covered_end = win_end if eof else next_cursor

        if segs and need_translate and translator is not None:
            originals = [s['o'] for s in segs]
            translated = translator.translate_batch(
                originals,
                source_lang=detected or source_lang,
                target_lang=target_lang,
                history=history,
                cancel_event=cancel_event,
            )
            for s, tr_text in zip(segs, translated):
                s['t'] = tr_text or ''
        else:
            for s in segs:
                s.setdefault('t', '')

        return detected, segs, covered_end, eof

    def _live_worker_loop(self, session, video_path, cfg):
        need_translate = (
            session.display_mode != 'original'
            and cfg['translator']['backend'] != 'none'
        )
        history = [(c['o'], c['t']) for c in session.cues[-3:] if c.get('o') and c.get('t')]
        cursor = session.seek_cursor
        try:
            with self._lock:
                session.status = 'running'
            while not self._closed.is_set():
                with self._lock:
                    if self._live is not session:
                        break
                    if session.seek_requested:
                        cursor = session.seek_cursor
                        session.seek_requested = False
                        session.cancel_ev.clear()
                    play_pos = session.play_pos
                    quick = session.quick_next
                    coverage_snapshot = list(session.coverage)

                if cursor >= session.duration - 0.15:
                    # Check if earlier portions before initial seek remain uncovered; if full video covered, mark complete.
                    first_gap = next_uncovered_start(coverage_snapshot, 0.0, session.duration)
                    if first_gap is None:
                        with self._lock:
                            session.complete = True
                            session.status = 'ready'
                            session.dirty = True
                            session.seq += 1
                        self._flush_session(session)
                        self._emit_live({
                            'cmd': 'sub_append',
                            'video_id': session.video_id,
                            'cues': list(session.cues),
                            'complete': True,
                            'status': 'ready',
                            'seq': session.seq,
                        })
                        break
                    # Wait for seek or heartbeat
                    session.wake_ev.wait(timeout=0.4)
                    session.wake_ev.clear()
                    continue

                # Skip over already-cached intervals immediately
                uncovered = next_uncovered_start(coverage_snapshot, cursor, min(session.duration, play_pos + _LOOKAHEAD_CAP))
                if uncovered is None:
                    # Ahead buffer is fully covered up to play_pos + LOOKAHEAD_CAP
                    session.wake_ev.wait(timeout=0.35)
                    session.wake_ev.clear()
                    continue
                cursor = uncovered

                win_len = _QUICK_START_WIN if quick else _STEADY_WIN
                if session.duration < 35000.0:
                    win_len = min(win_len, max(0.5, session.duration - cursor))
                try:
                    detected, segs, covered_end, eof = self._process_window(
                        video_path, cursor, win_len,
                        source_lang=session.source_lang,
                        target_lang=session.target_lang,
                        need_translate=need_translate,
                        cfg=cfg,
                        cancel_event=session.cancel_ev,
                        history=history,
                    )
                except SubtitleCancelled:
                    with self._lock:
                        if self._live is not session:
                            break
                        # Seek preempted current chunk — clear cancel flag and loop on new cursor!
                        if session.seek_requested:
                            session.cancel_ev.clear()
                            continue
                        break

                with self._lock:
                    if self._live is not session:
                        break
                    if session.seek_requested:
                        # Discard stale chunk from before seek
                        continue
                    session.quick_next = False
                    if detected and not session.detected_lang:
                        session.detected_lang = detected
                    with self._backend_lock:
                        if self._asr:
                            session.asr_model = self._asr.model_label
                        if self._translator:
                            session.trans_model = self._translator.model_label
                    if segs:
                        session.cues = merge_cues(session.cues, segs)
                        for s in segs:
                            if s.get('o') and s.get('t'):
                                history.append((s['o'], s['t']))
                        history = history[-3:]
                    session.coverage = merge_coverage(session.coverage, cursor, covered_end)
                    if eof and session.duration >= 35000.0:
                        session.duration = covered_end
                    if next_uncovered_start(session.coverage, 0.0, session.duration) is None:
                        session.complete = True
                        session.status = 'ready'
                    session.dirty = True
                    session.seq += 1
                    need_flush = session.complete or (time.monotonic() - session.last_flush >= _CACHE_FLUSH_INTERVAL)
                    snapshot_cues = list(session.cues)
                    snapshot_seq = session.seq
                    snapshot_complete = session.complete
                    snapshot_status = session.status

                if need_flush:
                    self._flush_session(session)

                self._emit_live({
                    'cmd': 'sub_append',
                    'video_id': session.video_id,
                    'cues': snapshot_cues,
                    'complete': snapshot_complete,
                    'status': snapshot_status,
                    'detected_lang': session.detected_lang,
                    'seq': snapshot_seq,
                })
                cursor = covered_end
                if snapshot_complete:
                    break
        except Exception as exc:
            with self._lock:
                if self._live is session:
                    session.status = 'error'
                    session.error = str(exc)
                    session.seq += 1
            self._emit_live({
                'cmd': 'sub_append',
                'video_id': session.video_id,
                'cues': list(session.cues),
                'complete': session.complete,
                'status': 'error',
                'message': str(exc),
                'seq': session.seq,
            })
        finally:
            self._flush_session(session)
            with self._lock:
                if self._live is session and session.status == 'running':
                    session.status = 'ready' if session.complete else 'idle'
                if self._live is None or self._live.status != 'running':
                    self._pregen_pause.clear()

    # ── Background Full-Video Pre-Generation ──────────────────────────────────

    def pregen_status(self):
        with self._pregen_lock:
            return dict(self._pregen_state)

    def start_pregen(self, video_ids, *, source_lang=None, target_lang=None, force=False):
        cfg = self.get_config()
        if not cfg['enabled']:
            raise PermissionError('AI 实时字幕功能未开启，请先在设置中启用。')
        ids = [int(x) for x in dict.fromkeys(video_ids or ())]
        if not ids:
            raise ValueError('请选择要预生成字幕的视频。')
        src_lang = str(source_lang or cfg['source_lang'] or 'auto').strip()[:32] or 'auto'
        tgt_lang = str(target_lang or cfg['target_lang'] or 'zh-CN').strip()[:32] or 'zh-CN'
        with self._pregen_lock:
            if self._pregen_state.get('running'):
                raise ValueError('已有字幕预生成任务正在进行中。')
            self._pregen_cancel.clear()
            self._pregen_state = {
                'running': True,
                'total': len(ids),
                'done': 0,
                'current_video_id': ids[0],
                'current_name': '',
                'progress': 0.0,
                'errors': [],
                'cancelled': False,
            }
            t = threading.Thread(
                target=self._pregen_worker_loop,
                args=(ids, src_lang, tgt_lang, bool(force), cfg),
                daemon=True,
            )
            self._pregen_thread = t
            t.start()
        return self.pregen_status()

    def cancel_pregen(self):
        self._pregen_cancel.set()
        with self._pregen_lock:
            t = self._pregen_thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=3.0)
        return self.pregen_status()

    def _emit_pregen(self):
        if self.on_pregen_event:
            try:
                self.on_pregen_event(self.pregen_status())
            except Exception:
                pass

    def _pregen_worker_loop(self, video_ids, src_lang, tgt_lang, force, cfg):
        need_translate = cfg['translator']['backend'] != 'none'
        done = 0
        errors = []
        try:
            for vid in video_ids:
                if self._pregen_cancel.is_set() or self._closed.is_set():
                    break
                store = self._open_store()
                try:
                    video = store.video(vid)
                    cached = None if force else store.subtitle_cache(vid, source_lang=src_lang, target_lang=tgt_lang)
                except Exception as exc:
                    errors.append(str(exc))
                    done += 1
                    continue
                finally:
                    store.close(checkpoint=False)

                with self._pregen_lock:
                    self._pregen_state.update(current_video_id=vid, current_name=video['name'], done=done, progress=0.0)
                self._emit_pregen()

                if cached is not None and cached.get('complete'):
                    done += 1
                    continue

                target_path = resolve_video(video['root'], video['relative_path'])
                if not target_path.is_file():
                    errors.append(f'视频离线：{video["name"]}')
                    done += 1
                    continue

                duration = float(video.get('duration') or 0.0) or 36000.0
                cues = list(cached['cues']) if cached else []
                coverage = list(cached['coverage']) if cached else []
                detected_lang = str(cached.get('detected_lang', '')) if cached else ''
                history = [(c['o'], c['t']) for c in cues[-3:] if c.get('o') and c.get('t')]
                cursor = 0.0
                last_flush = time.monotonic()
                completed = False

                try:
                    while not self._pregen_cancel.is_set() and not self._closed.is_set():
                        # Yield automatically while live playback is running
                        while self._pregen_pause.is_set() and not self._pregen_cancel.is_set() and not self._closed.is_set():
                            time.sleep(0.25)
                        if self._pregen_cancel.is_set() or self._closed.is_set():
                            break
                        nxt = next_uncovered_start(coverage, cursor, duration)
                        if nxt is None:
                            completed = True
                            break
                        cursor = nxt
                        win_len = _STEADY_WIN if duration >= 35000.0 else min(_STEADY_WIN, max(0.5, duration - cursor))
                        det, segs, covered_end, eof = self._process_window(
                            target_path, cursor, win_len,
                            source_lang=src_lang, target_lang=tgt_lang,
                            need_translate=need_translate, cfg=cfg,
                            cancel_event=self._pregen_cancel, history=history,
                        )
                        if det and not detected_lang:
                            detected_lang = det
                        if segs:
                            cues = merge_cues(cues, segs)
                            for s in segs:
                                if s.get('o') and s.get('t'):
                                    history.append((s['o'], s['t']))
                            history = history[-3:]
                        coverage = merge_coverage(coverage, cursor, covered_end)
                        if eof and duration >= 35000.0:
                            duration = covered_end
                        cursor = covered_end
                        pct = min(1.0, cursor / max(1.0, duration)) if duration < 35000.0 else 0.0
                        with self._pregen_lock:
                            self._pregen_state['progress'] = round(pct, 3)
                        self._emit_pregen()
                        if time.monotonic() - last_flush >= _CACHE_FLUSH_INTERVAL:
                            self._save_pregen_doc(video, src_lang, tgt_lang, detected_lang, cues, coverage, False)
                            last_flush = time.monotonic()
                        if eof or next_uncovered_start(coverage, 0.0, duration) is None:
                            completed = True
                            break
                    self._save_pregen_doc(video, src_lang, tgt_lang, detected_lang, cues, coverage, completed)
                except SubtitleCancelled:
                    self._save_pregen_doc(video, src_lang, tgt_lang, detected_lang, cues, coverage, False)
                    break
                except Exception as exc:
                    errors.append(f'{video["name"]}: {exc}')
                done += 1
        finally:
            with self._pregen_lock:
                self._pregen_state.update(
                    running=False,
                    done=done,
                    progress=1.0 if not self._pregen_cancel.is_set() else self._pregen_state.get('progress', 0.0),
                    errors=errors,
                    cancelled=self._pregen_cancel.is_set(),
                )
            self._emit_pregen()

    def _save_pregen_doc(self, video, src_lang, tgt_lang, detected_lang, cues, coverage, complete):
        with self._backend_lock:
            asr_label = self._asr.model_label if self._asr else ''
            tr_label = self._translator.model_label if self._translator else ''
        doc = {
            'v': 1,
            'detected_lang': detected_lang,
            'asr_model': asr_label,
            'trans_model': tr_label,
            'coverage': coverage,
            'cues': cues,
        }
        store = self._open_store()
        try:
            store.save_subtitle_cache(video, doc, source_lang=src_lang, target_lang=tgt_lang, complete=complete)
        except Exception:
            pass
        finally:
            store.close(checkpoint=False)

    def shutdown(self):
        self._closed.set()
        self.stop_live()
        self.cancel_pregen()
        self.unload_models()
