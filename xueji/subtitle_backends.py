"""Hardware probe, FFmpeg in-memory audio slicer, and pluggable offline ASR / translation backends."""
from abc import ABC, abstractmethod
import copy
import gc
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from .subtitle_codec import DISPLAY_MODES
from .thumbnails import find_ffmpeg
from .win32_ui import ProcessJob

ASR_BACKENDS = ('faster_whisper', 'mock')
TRANSLATOR_BACKENDS = ('none', 'llama_local', 'openai_compat', 'mock')

DEFAULT_SUBTITLE_CONFIG = {
    'enabled': False,
    'allow_mobile': False,
    'display_mode': 'bilingual',
    'source_lang': 'auto',
    'target_lang': 'zh-CN',
    'device': 'auto',
    'idle_unload_sec': 180,
    'model_dir': '',
    'asr': {
        'backend': 'faster_whisper',
        'model': 'auto',
        'compute_type': 'auto',
        'vad_filter': True,
    },
    'translator': {
        'backend': 'llama_local',
        'model_path': '',
        'gpu_layers': 'auto',
        'endpoint': 'http://127.0.0.1:11434/v1',
        'endpoint_model': '',
        'api_key': '',
        'allow_remote_endpoint': False,
    },
    'style': {
        'font_size': 28,
        'bottom_margin': 42,
        'trans_color': '#FFF6D6',
        'orig_color': '#CBD5E1',
    },
}


class SubtitleCancelled(Exception):
    """Raised when an active audio slice, ASR, or translation step is preempted or stopped."""


def default_model_dir():
    base = os.environ.get('LOCALAPPDATA') or str(Path.home())
    return Path(base) / 'XueJi' / 'models'


def resolve_model_dir(cfg=None):
    raw = str((cfg or {}).get('model_dir') or '').strip()
    if raw:
        return Path(raw)
    return default_model_dir()


def merge_subtitle_config(raw=None):
    """Deep-merge user subtitle preferences onto defaults with strict clamping and validation."""
    cfg = copy.deepcopy(DEFAULT_SUBTITLE_CONFIG)
    if not isinstance(raw, dict):
        return cfg

    cfg['enabled'] = bool(raw.get('enabled', cfg['enabled']))
    cfg['allow_mobile'] = bool(raw.get('allow_mobile', cfg['allow_mobile']))
    mode = str(raw.get('display_mode') or cfg['display_mode']).strip()
    cfg['display_mode'] = mode if mode in DISPLAY_MODES else 'bilingual'
    cfg['source_lang'] = str(raw.get('source_lang') or 'auto').strip()[:32] or 'auto'
    cfg['target_lang'] = str(raw.get('target_lang') or 'zh-CN').strip()[:32] or 'zh-CN'
    dev = str(raw.get('device') or 'auto').strip().lower()
    cfg['device'] = dev if dev in ('auto', 'cuda', 'cpu') else 'auto'
    try:
        idle = int(raw.get('idle_unload_sec', cfg['idle_unload_sec']))
    except (TypeError, ValueError):
        idle = cfg['idle_unload_sec']
    cfg['idle_unload_sec'] = max(0, min(3600, idle))
    cfg['model_dir'] = str(raw.get('model_dir') or '').strip()

    asr_in = raw.get('asr') if isinstance(raw.get('asr'), dict) else {}
    asr_backend = str(asr_in.get('backend') or cfg['asr']['backend']).strip()
    cfg['asr']['backend'] = asr_backend if asr_backend in ASR_BACKENDS else 'faster_whisper'
    cfg['asr']['model'] = str(asr_in.get('model') or 'auto').strip()[:120] or 'auto'
    ct = str(asr_in.get('compute_type') or 'auto').strip()
    cfg['asr']['compute_type'] = ct if ct in ('auto', 'int8', 'int8_float16', 'float16', 'float32') else 'auto'
    cfg['asr']['vad_filter'] = bool(asr_in.get('vad_filter', True))

    tr_in = raw.get('translator') if isinstance(raw.get('translator'), dict) else {}
    tr_backend = str(tr_in.get('backend') or cfg['translator']['backend']).strip()
    cfg['translator']['backend'] = tr_backend if tr_backend in TRANSLATOR_BACKENDS else 'llama_local'
    cfg['translator']['model_path'] = str(tr_in.get('model_path') or '').strip()
    gl = tr_in.get('gpu_layers', 'auto')
    if str(gl).strip().lower() == 'auto':
        cfg['translator']['gpu_layers'] = 'auto'
    else:
        try:
            cfg['translator']['gpu_layers'] = max(0, min(999, int(gl)))
        except (TypeError, ValueError):
            cfg['translator']['gpu_layers'] = 'auto'
    cfg['translator']['endpoint'] = str(tr_in.get('endpoint') or cfg['translator']['endpoint']).strip()[:300]
    cfg['translator']['endpoint_model'] = str(tr_in.get('endpoint_model') or '').strip()[:160]
    cfg['translator']['api_key'] = str(tr_in.get('api_key') or '').strip()[:256]
    cfg['translator']['allow_remote_endpoint'] = bool(tr_in.get('allow_remote_endpoint', False))

    st_in = raw.get('style') if isinstance(raw.get('style'), dict) else {}
    try:
        fs = int(st_in.get('font_size', cfg['style']['font_size']))
    except (TypeError, ValueError):
        fs = cfg['style']['font_size']
    try:
        bm = int(st_in.get('bottom_margin', cfg['style']['bottom_margin']))
    except (TypeError, ValueError):
        bm = cfg['style']['bottom_margin']
    cfg['style']['font_size'] = max(14, min(64, fs))
    cfg['style']['bottom_margin'] = max(8, min(220, bm))
    for ck in ('trans_color', 'orig_color'):
        val = str(st_in.get(ck) or cfg['style'][ck]).strip()
        if re.fullmatch(r'#[0-9a-fA-F]{6}', val):
            cfg['style'][ck] = val.upper()
    return cfg


def find_llama_server(model_dir=None):
    """Locate llama-server executable across local build, appdata, model dir, bundle, or PATH."""
    names = ('llama-server.exe', 'llama-server') if os.name == 'nt' else ('llama-server',)
    roots = []
    if getattr(sys, 'frozen', False):
        roots.append(Path(sys._MEIPASS) / 'bin')
        roots.append(Path(sys.executable).parent / 'bin')
    else:
        repo = Path(__file__).resolve().parents[1]
        roots.append(repo / '.build' / 'llama')
        roots.append(repo / '.build' / 'bin')
    appdata_bin = Path(os.environ.get('LOCALAPPDATA') or str(Path.home())) / 'XueJi' / 'bin'
    roots.append(appdata_bin)
    if model_dir:
        roots.append(Path(model_dir) / 'bin')
        roots.append(Path(model_dir))
    for directory in roots:
        for name in names:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _probe_nvidia_gpu():
    smi = shutil.which('nvidia-smi')
    if not smi:
        return '', 0
    try:
        proc = subprocess.run(
            [smi, '--query-gpu=name,memory.total', '--format=csv,noheader,nounits'],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if proc.returncode != 0:
            return '', 0
        first = (proc.stdout or '').strip().splitlines()[0]
        parts = [p.strip() for p in first.split(',')]
        name = parts[0] if parts else ''
        vram = int(float(parts[1])) if len(parts) > 1 and parts[1] else 0
        return name, vram
    except Exception:
        return '', 0


def detect_hardware(cfg=None):
    """Probe local GPU/CUDA capability, installed inference libraries, and local model files."""
    merged = merge_subtitle_config(cfg)
    model_dir = resolve_model_dir(merged)
    gpu_name, gpu_vram_mb = _probe_nvidia_gpu()
    fw_installed = importlib.util.find_spec('faster_whisper') is not None
    ct2_installed = importlib.util.find_spec('ctranslate2') is not None
    cuda_ready = False
    if ct2_installed:
        try:
            import ctranslate2
            cuda_ready = bool(ctranslate2.get_cuda_device_count() > 0)
        except Exception:
            cuda_ready = False
    elif gpu_name and gpu_vram_mb >= 2048:
        # NVIDIA GPU present even before ctranslate2 is installed
        cuda_ready = False

    llama_path = find_llama_server(model_dir)
    local_gguf = []
    local_whisper = []
    if model_dir.is_dir():
        try:
            for item in sorted(model_dir.rglob('*.gguf')):
                if item.is_file():
                    local_gguf.append(str(item))
                    if len(local_gguf) >= 30:
                        break
        except OSError:
            pass
        try:
            for item in sorted(model_dir.rglob('model.bin')):
                if item.is_file():
                    local_whisper.append(str(item.parent))
                    if len(local_whisper) >= 20:
                        break
        except OSError:
            pass

    rec_device = 'cuda' if (cuda_ready or (gpu_name and gpu_vram_mb >= 4096)) else 'cpu'
    rec_model = 'large-v3-turbo' if (rec_device == 'cuda' and gpu_vram_mb >= 6000) else 'small'
    return {
        'gpu_name': gpu_name,
        'gpu_vram_mb': gpu_vram_mb,
        'cuda_ready': cuda_ready,
        'cpu_count': os.cpu_count() or 4,
        'recommended_device': rec_device,
        'recommended_asr_model': rec_model,
        'faster_whisper_installed': fw_installed,
        'ctranslate2_installed': ct2_installed,
        'llama_server_path': str(llama_path) if llama_path else '',
        'model_dir': str(model_dir),
        'model_dir_exists': model_dir.is_dir(),
        'local_gguf_models': local_gguf,
        'local_whisper_models': local_whisper,
    }


def extract_audio_pcm(video_path, start_sec, duration_sec, *, sample_rate=16000, cancel_event=None, timeout=30.0):
    """Decode a slice of video audio into 16-bit mono PCM bytes strictly in RAM (source file read-only)."""
    if cancel_event is not None and cancel_event.is_set():
        raise SubtitleCancelled()
    ffmpeg = find_ffmpeg()
    cmd = [
        str(ffmpeg),
        '-hide_banner',
        '-loglevel', 'error',
        '-nostdin',
        '-ss', f'{max(0.0, float(start_sec)):.3f}',
        '-t', f'{max(0.1, float(duration_sec)):.3f}',
        '-i', str(video_path),
        '-vn', '-sn', '-dn',
        '-ac', '1',
        '-ar', str(int(sample_rate)),
        '-f', 's16le',
        'pipe:1',
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    chunks = []
    stderr_chunks = []

    def _drain(stream, bucket):
        try:
            while True:
                data = stream.read(65536)
                if not data:
                    break
                bucket.append(data)
        except OSError:
            pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
    t_out.start()
    t_err.start()
    deadline = time.monotonic() + float(timeout)
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                proc.wait(timeout=3)
                raise SubtitleCancelled()
            if time.monotonic() > deadline:
                proc.kill()
                proc.wait(timeout=3)
                raise TimeoutError('音频解码超时。')
            time.sleep(0.025)
    finally:
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        for s in (proc.stdout, proc.stderr):
            if s:
                try:
                    s.close()
                except OSError:
                    pass
    if cancel_event is not None and cancel_event.is_set():
        raise SubtitleCancelled()
    if proc.returncode != 0:
        err = b''.join(stderr_chunks).decode('utf-8', 'replace').strip()
        raise RuntimeError(f'FFmpeg 音频提取失败：{err or proc.returncode}')
    return b''.join(chunks)


class AsrBackend(ABC):
    """Abstract speech-to-text backend operating on 16kHz mono s16le PCM bytes."""

    @property
    def model_label(self):
        return self.__class__.__name__

    @property
    def is_loaded(self):
        return False

    @abstractmethod
    def transcribe_chunk(self, pcm_bytes, *, sample_rate=16000, offset_sec=0.0,
                         source_lang='auto', vad_filter=True, cancel_event=None):
        """Return (detected_lang, [{'s': float, 'e': float, 'o': str}, ...])."""

    def unload(self):
        pass


class FasterWhisperBackend(AsrBackend):
    """Lazy-loaded CTranslate2 faster-whisper backend supporting CUDA FP16/INT8 and CPU INT8."""

    def __init__(self, cfg):
        self.cfg = merge_subtitle_config(cfg)
        self._lock = threading.Lock()
        self._model = None
        self._resolved_model = ''
        self._resolved_device = ''

    @property
    def model_label(self):
        return self._resolved_model or self.cfg['asr']['model']

    @property
    def is_loaded(self):
        return self._model is not None

    def _resolve_params(self):
        hw = detect_hardware(self.cfg)
        device = self.cfg['device']
        if device == 'auto':
            device = 'cuda' if hw['cuda_ready'] else 'cpu'
        compute = self.cfg['asr']['compute_type']
        if compute == 'auto':
            compute = 'int8_float16' if device == 'cuda' else 'int8'
        model = self.cfg['asr']['model']
        if model == 'auto':
            model = 'large-v3-turbo' if (device == 'cuda' and hw['gpu_vram_mb'] >= 6000) else 'small'
        return model, device, compute

    def _ensure_loaded(self):
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise RuntimeError(
                    '尚未安装 faster-whisper。请先安装离线语音识别依赖（见 BUILD_ENV.md）。'
                ) from exc
            model_name, device, compute = self._resolve_params()
            model_dir = resolve_model_dir(self.cfg)
            model_dir.mkdir(parents=True, exist_ok=True)
            # If user placed an unpacked local directory matching model_name, load it offline directly.
            local_candidate = Path(model_name)
            if not local_candidate.is_dir():
                for candidate in (
                    model_dir / model_name,
                    model_dir / f'faster-whisper-{model_name}',
                    model_dir / 'whisper' / model_name,
                ):
                    if candidate.is_dir() and (candidate / 'model.bin').is_file():
                        local_candidate = candidate
                        break
            target = str(local_candidate) if local_candidate.is_dir() else model_name
            cpu_threads = min(6, max(2, (os.cpu_count() or 4) - 2))
            self._model = WhisperModel(
                target,
                device=device,
                compute_type=compute,
                cpu_threads=cpu_threads,
                download_root=str(model_dir),
            )
            self._resolved_model = f'{model_name} ({device}/{compute})'
            self._resolved_device = device
            return self._model

    def transcribe_chunk(self, pcm_bytes, *, sample_rate=16000, offset_sec=0.0,
                         source_lang='auto', vad_filter=True, cancel_event=None):
        if cancel_event is not None and cancel_event.is_set():
            raise SubtitleCancelled()
        if not pcm_bytes or len(pcm_bytes) < 320:
            return '', []
        model = self._ensure_loaded()
        try:
            import numpy as np
        except ImportError as exc:
            raise RuntimeError('缺少 numpy 依赖，无法解码音频缓冲。') from exc
        audio = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        lang = None if (not source_lang or source_lang == 'auto') else source_lang
        segments, info = model.transcribe(
            audio,
            language=lang,
            vad_filter=bool(vad_filter),
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            beam_size=3,
        )
        cues = []
        for seg in segments:
            if cancel_event is not None and cancel_event.is_set():
                raise SubtitleCancelled()
            text = (seg.text or '').strip()
            if not text:
                continue
            s = max(0.0, float(offset_sec) + float(seg.start))
            e = max(s + 0.1, float(offset_sec) + float(seg.end))
            cues.append({'s': round(s, 3), 'e': round(e, 3), 'o': text})
        detected = str(getattr(info, 'language', '') or '')
        return detected, cues

    def unload(self):
        with self._lock:
            if self._model is not None:
                self._model = None
                self._resolved_model = ''
                self._resolved_device = ''
        gc.collect()


class MockAsrBackend(AsrBackend):
    """Deterministic lightweight ASR backend for GPU-less laptop development and automated tests."""

    def __init__(self, *, delay_sec=0.0, segments_fn=None, detected_lang='en'):
        self.delay_sec = float(delay_sec)
        self.segments_fn = segments_fn
        self.detected_lang = detected_lang
        self.calls = []
        self._loaded = False

    @property
    def model_label(self):
        return 'mock-asr'

    @property
    def is_loaded(self):
        return self._loaded

    def transcribe_chunk(self, pcm_bytes, *, sample_rate=16000, offset_sec=0.0,
                         source_lang='auto', vad_filter=True, cancel_event=None):
        if cancel_event is not None and cancel_event.is_set():
            raise SubtitleCancelled()
        self._loaded = True
        dur = len(pcm_bytes) / float(sample_rate * 2) if pcm_bytes else 0.0
        self.calls.append((offset_sec, dur, source_lang))
        if self.delay_sec > 0:
            deadline = time.monotonic() + self.delay_sec
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise SubtitleCancelled()
                time.sleep(0.01)
        if self.segments_fn is not None:
            return self.detected_lang, self.segments_fn(offset_sec, dur, pcm_bytes)
        if dur < 0.2:
            return self.detected_lang, []
        mid = min(dur, 4.0)
        cues = [{'s': round(offset_sec + 0.2, 3), 'e': round(offset_sec + mid - 0.1, 3),
                 'o': f'Sample line at {offset_sec:.1f}s'}]
        if dur > 6.5:
            cues.append({
                's': round(offset_sec + mid + 0.2, 3),
                'e': round(offset_sec + min(dur - 0.6, mid + 3.5), 3),
                'o': f'Next line at {offset_sec + mid:.1f}s',
            })
        return self.detected_lang, cues

    def unload(self):
        self._loaded = False


class TranslatorBackend(ABC):
    """Abstract context-aware batch translator for subtitle cues."""

    @property
    def model_label(self):
        return self.__class__.__name__

    @property
    def is_loaded(self):
        return False

    @abstractmethod
    def translate_batch(self, lines, *, source_lang='auto', target_lang='zh-CN', history=(), cancel_event=None):
        """Translate a list of subtitle strings, returning a list of identical length."""

    def unload(self):
        pass


class NullTranslator(TranslatorBackend):
    @property
    def model_label(self):
        return 'none'

    def translate_batch(self, lines, *, source_lang='auto', target_lang='zh-CN', history=(), cancel_event=None):
        return ['' for _ in lines]


class MockTranslator(TranslatorBackend):
    def __init__(self, *, delay_sec=0.0, translate_fn=None):
        self.delay_sec = float(delay_sec)
        self.translate_fn = translate_fn
        self.calls = []
        self._loaded = False

    @property
    def model_label(self):
        return 'mock-translator'

    @property
    def is_loaded(self):
        return self._loaded

    def translate_batch(self, lines, *, source_lang='auto', target_lang='zh-CN', history=(), cancel_event=None):
        if cancel_event is not None and cancel_event.is_set():
            raise SubtitleCancelled()
        self._loaded = True
        self.calls.append((list(lines), source_lang, target_lang, list(history)))
        if self.delay_sec > 0:
            deadline = time.monotonic() + self.delay_sec
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise SubtitleCancelled()
                time.sleep(0.01)
        if self.translate_fn is not None:
            return self.translate_fn(lines, history)
        return [f'[译] {line}' for line in lines]

    def unload(self):
        self._loaded = False


_CJK_RE = re.compile(r'[\u4e00-\u9fff]')
_KANA_RE = re.compile(r'[\u3040-\u30ff]')
_HANGUL_RE = re.compile(r'[\uac00-\ud7af]')


def _is_already_chinese(text):
    clean = re.sub(r'[\s0-9\W_]+', '', str(text or ''))
    if not clean:
        return True
    if _KANA_RE.search(clean) or _HANGUL_RE.search(clean):
        return False
    cjk = len(_CJK_RE.findall(clean))
    return (cjk / len(clean)) >= 0.72


def _build_translation_messages(lines, source_lang, target_lang, history):
    lang_label = '简体中文' if target_lang.lower().startswith('zh') else target_lang
    sys_msg = (
        f'你是专业影视与课程字幕翻译助手。将输入台词自然、准确、简洁地翻译为{lang_label}。'
        '仅返回严格 JSON 对象，格式为 {"items":[{"i":0,"t":"译文"}]}，不要输出多余说明或代码块。'
    )
    payload = {
        'source_lang': source_lang or 'auto',
        'target_lang': target_lang or 'zh-CN',
        'prev_context': [{'o': o, 't': t} for o, t in list(history)[-3:]],
        'lines': [{'i': idx, 'o': text} for idx, text in enumerate(lines)],
    }
    return [
        {'role': 'system', 'content': sys_msg},
        {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
    ]


def _parse_translation_response(content, expected_count):
    text = str(content or '').strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
    # Try strict JSON first
    start = text.find('{')
    end = text.rfind('}')
    if start >= 0 and end > start:
        try:
            obj = json.loads(text[start:end + 1])
            items = obj.get('items') if isinstance(obj, dict) else None
            if isinstance(items, list):
                by_idx = {}
                for item in items:
                    if isinstance(item, dict) and 'i' in item and 't' in item:
                        by_idx[int(item['i'])] = str(item['t']).strip()
                if len(by_idx) == expected_count and all(i in by_idx for i in range(expected_count)):
                    return [by_idx[i] for i in range(expected_count)]
        except (ValueError, TypeError):
            pass
    # Fallback: single line response for single input
    if expected_count == 1 and text and '\n' not in text:
        return [text.strip('"\' ')]
    return None


def _is_loopback_host(host):
    h = (host or '').strip().lower()
    return h in ('127.0.0.1', 'localhost', '::1')


class OpenAICompatTranslator(TranslatorBackend):
    """Stdlib HTTP client for OpenAI-compatible /v1/chat/completions (llama-server, Ollama, LM Studio)."""

    def __init__(self, endpoint, *, model='', api_key='', allow_remote=False, timeout=25.0):
        self.endpoint = str(endpoint or '').strip().rstrip('/')
        self.model = str(model or '').strip()
        self.api_key = str(api_key or '').strip()
        self.allow_remote = bool(allow_remote)
        self.timeout = float(timeout)

    @property
    def model_label(self):
        return self.model or self.endpoint

    @property
    def is_loaded(self):
        return bool(self.endpoint)

    def _chat(self, messages, cancel_event=None):
        if cancel_event is not None and cancel_event.is_set():
            raise SubtitleCancelled()
        parsed = urlsplit(self.endpoint)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname:
            raise ValueError('翻译接口地址无效。')
        if not self.allow_remote and not _is_loopback_host(parsed.hostname):
            raise ValueError('默认仅允许访问本机（127.0.0.1 / localhost）翻译服务。如需连接远端，请在设置中手动开启。')
        base_path = parsed.path.rstrip('/')
        path = base_path + '/chat/completions' if not base_path.endswith('/chat/completions') else base_path
        conn_cls = http.client.HTTPSConnection if parsed.scheme == 'https' else http.client.HTTPConnection
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        body = json.dumps({
            'model': self.model or 'local',
            'messages': messages,
            'temperature': 0.1,
            'stream': False,
        }, ensure_ascii=False).encode('utf-8')
        headers = {'Content-Type': 'application/json; charset=utf-8'}
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'
        conn = conn_cls(parsed.hostname, port, timeout=self.timeout)
        try:
            conn.request('POST', path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            if resp.status != 200:
                raise RuntimeError(f'翻译服务返回 HTTP {resp.status}: {raw[:200].decode("utf-8", "replace")}')
            data = json.loads(raw.decode('utf-8'))
            return data['choices'][0]['message']['content']
        finally:
            conn.close()

    def translate_batch(self, lines, *, source_lang='auto', target_lang='zh-CN', history=(), cancel_event=None):
        if not lines:
            return []
        if cancel_event is not None and cancel_event.is_set():
            raise SubtitleCancelled()
        # Skip lines already in Chinese when translating to zh-CN
        out = [''] * len(lines)
        pending_idx = []
        pending_lines = []
        for idx, text in enumerate(lines):
            if target_lang.lower().startswith('zh') and _is_already_chinese(text):
                out[idx] = ''
            else:
                pending_idx.append(idx)
                pending_lines.append(text)
        if not pending_lines:
            return out
        msgs = _build_translation_messages(pending_lines, source_lang, target_lang, history)
        content = self._chat(msgs, cancel_event=cancel_event)
        parsed = _parse_translation_response(content, len(pending_lines))
        if parsed is not None:
            for idx, tr in zip(pending_idx, parsed):
                out[idx] = tr
            return out
        # Graceful per-line fallback when batch JSON formatting drifted
        for idx, text in zip(pending_idx, pending_lines):
            if cancel_event is not None and cancel_event.is_set():
                raise SubtitleCancelled()
            try:
                single = self._chat(
                    _build_translation_messages([text], source_lang, target_lang, history),
                    cancel_event=cancel_event,
                )
                one = _parse_translation_response(single, 1)
                out[idx] = one[0] if one else ''
            except SubtitleCancelled:
                raise
            except Exception:
                out[idx] = ''
        return out


class LlamaServerTranslator(TranslatorBackend):
    """Managed local llama-server.exe subprocess (GGUF on CUDA or CPU) bound to a Windows Job Object."""

    def __init__(self, cfg):
        self.cfg = merge_subtitle_config(cfg)
        self._lock = threading.Lock()
        self._proc = None
        self._job = ProcessJob()
        self._client = None
        self._port = 0
        self._model_name = ''

    @property
    def model_label(self):
        return self._model_name or Path(self.cfg['translator']['model_path'] or 'gguf').name

    @property
    def is_loaded(self):
        return self._proc is not None and self._proc.poll() is None

    @staticmethod
    def _pick_free_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', 0))
            return s.getsockname()[1]

    def _resolve_gguf_path(self):
        raw = str(self.cfg['translator']['model_path'] or '').strip()
        if raw:
            p = Path(raw)
            if p.is_file():
                return p
            raise FileNotFoundError(f'指定的 GGUF 翻译模型不存在：{p}')
        mdir = resolve_model_dir(self.cfg)
        if mdir.is_dir():
            candidates = sorted(mdir.rglob('*.gguf'))
            if candidates:
                return candidates[0]
        raise FileNotFoundError(f'未在模型目录（{mdir}）找到 .gguf 翻译模型，请在设置中配置路径或放入模型文件。')

    def _ensure_started(self, cancel_event=None):
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._client is not None:
                return self._client
            self._stop_unlocked()
            model_dir = resolve_model_dir(self.cfg)
            exe = find_llama_server(model_dir)
            if exe is None:
                raise FileNotFoundError('未找到 llama-server.exe，请参考 BUILD_ENV.md 放置离线推理程序，或改用本机 Ollama。')
            gguf = self._resolve_gguf_path()
            hw = detect_hardware(self.cfg)
            device = self.cfg['device']
            if device == 'auto':
                device = 'cuda' if (hw['cuda_ready'] or (hw['gpu_name'] and hw['gpu_vram_mb'] >= 4096)) else 'cpu'
            gl = self.cfg['translator']['gpu_layers']
            ngl = (99 if device == 'cuda' else 0) if gl == 'auto' else int(gl)
            threads = min(6, max(2, (os.cpu_count() or 4) - 2))
            port = self._pick_free_port()
            api_key = secrets.token_hex(16)
            cmd = [
                str(exe),
                '-m', str(gguf),
                '--host', '127.0.0.1',
                '--port', str(port),
                '--api-key', api_key,
                '-c', '4096',
                '-ngl', str(ngl),
                '--threads', str(threads),
                '--log-disable',
            ]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            self._job.assign(proc)
            self._proc = proc
            self._port = port
            self._model_name = gguf.name

            # Wait for /health readiness
            deadline = time.monotonic() + 30.0
            ready = False
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    self._stop_unlocked()
                    raise SubtitleCancelled()
                if proc.poll() is not None:
                    self._stop_unlocked()
                    raise RuntimeError(f'llama-server 启动失败（退出码 {proc.returncode}）。')
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=1.0)
                try:
                    conn.request('GET', '/health')
                    resp = conn.getresponse()
                    resp.read()
                    if resp.status == 200:
                        ready = True
                        break
                except OSError:
                    pass
                finally:
                    conn.close()
                time.sleep(0.15)
            if not ready:
                self._stop_unlocked()
                raise TimeoutError('等待 llama-server 加载模型超时。')
            self._client = OpenAICompatTranslator(
                f'http://127.0.0.1:{port}/v1',
                model=gguf.name,
                api_key=api_key,
                allow_remote=False,
                timeout=30.0,
            )
            return self._client

    def translate_batch(self, lines, *, source_lang='auto', target_lang='zh-CN', history=(), cancel_event=None):
        client = self._ensure_started(cancel_event=cancel_event)
        return client.translate_batch(
            lines,
            source_lang=source_lang,
            target_lang=target_lang,
            history=history,
            cancel_event=cancel_event,
        )

    def _stop_unlocked(self):
        proc = self._proc
        self._proc = None
        self._client = None
        self._port = 0
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except OSError:
                    pass
            except OSError:
                pass

    def unload(self):
        with self._lock:
            self._stop_unlocked()
        gc.collect()

    def close(self):
        self.unload()
        self._job.close()


def create_asr_backend(cfg):
    merged = merge_subtitle_config(cfg)
    kind = merged['asr']['backend']
    if kind == 'mock':
        return MockAsrBackend()
    return FasterWhisperBackend(merged)


def create_translator_backend(cfg):
    merged = merge_subtitle_config(cfg)
    kind = merged['translator']['backend']
    if kind == 'none':
        return NullTranslator()
    if kind == 'mock':
        return MockTranslator()
    if kind == 'openai_compat':
        tr = merged['translator']
        return OpenAICompatTranslator(
            tr['endpoint'],
            model=tr['endpoint_model'],
            api_key=tr['api_key'],
            allow_remote=tr['allow_remote_endpoint'],
        )
    return LlamaServerTranslator(merged)
