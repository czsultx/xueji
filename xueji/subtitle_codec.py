"""Pure-stdlib subtitle payload codec, interval merging, binary search, and SRT/VTT/ASS formatters."""
from bisect import bisect_right
import json
import math
import zlib

MAX_SUBTITLE_RAW_BYTES = 4 * 1024 * 1024
MAX_SUBTITLE_CUES = 20000
MAX_CUE_TEXT_LEN = 1000
MAX_COVERAGE_INTERVALS = 4000
DISPLAY_MODES = ('off', 'bilingual', 'translated', 'original')


def _clean_text(value):
    text = str(value or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    if len(text) > MAX_CUE_TEXT_LEN:
        text = text[:MAX_CUE_TEXT_LEN]
    return text


def normalize_cue(cue):
    if not isinstance(cue, dict):
        raise ValueError('字幕条目格式无效。')
    try:
        start = float(cue['s'])
        end = float(cue['e'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('字幕时间戳无效。') from exc
    if not (math.isfinite(start) and math.isfinite(end)) or start < 0 or end < start:
        raise ValueError('字幕时间戳范围无效。')
    orig = _clean_text(cue.get('o', ''))
    trans = _clean_text(cue.get('t', ''))
    return {
        's': round(start, 3),
        'e': round(end, 3),
        'o': orig,
        't': trans,
    }


def merge_coverage(intervals, start=None, end=None):
    """Merge [start, end] time intervals into sorted non-overlapping pairs."""
    raw = []
    for item in (intervals or ()):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError('字幕覆盖区间格式无效。')
        a, b = float(item[0]), float(item[1])
        if not (math.isfinite(a) and math.isfinite(b)) or a < 0 or b < a:
            raise ValueError('字幕覆盖区间范围无效。')
        if b > a:
            raw.append((round(a, 3), round(b, 3)))
    if start is not None and end is not None:
        a, b = float(start), float(end)
        if math.isfinite(a) and math.isfinite(b) and b > a >= 0:
            raw.append((round(a, 3), round(b, 3)))
    if not raw:
        return []
    raw.sort()
    merged = [[raw[0][0], raw[0][1]]]
    for a, b in raw[1:]:
        if a <= merged[-1][1] + 0.25:
            if b > merged[-1][1]:
                merged[-1][1] = b
        else:
            merged.append([a, b])
    if len(merged) > MAX_COVERAGE_INTERVALS:
        merged = merged[-MAX_COVERAGE_INTERVALS:]
    return merged


def is_covered(intervals, position, margin=0.2):
    """Return True if position falls within an already-transcribed coverage interval."""
    pos = float(position)
    for a, b in (intervals or ()):
        if a - margin <= pos <= b + margin:
            return True
    return False


def next_uncovered_start(intervals, start, end):
    """Return the first timestamp >= start (< end) not yet covered by intervals, or None if fully covered."""
    cur = max(0.0, float(start))
    limit = float(end)
    if cur >= limit:
        return None
    for a, b in (intervals or ()):
        if b <= cur + 0.05:
            continue
        if a <= cur + 0.25:
            cur = max(cur, b)
            if cur >= limit - 0.1:
                return None
        else:
            return cur
    return cur if cur < limit - 0.1 else None


def merge_cues(existing, incoming, *, dedup_tol=0.6):
    """Merge incoming cues into existing cues with midpoint deduplication and monotonic ordering."""
    result = [normalize_cue(c) for c in (existing or ()) if c.get('o') or c.get('t')]
    for raw in (incoming or ()):
        cue = normalize_cue(raw)
        if not cue['o'] and not cue['t']:
            continue
        mid = (cue['s'] + cue['e']) * 0.5
        replaced = False
        for i, prev in enumerate(result):
            pmid = (prev['s'] + prev['e']) * 0.5
            overlap = min(prev['e'], cue['e']) - max(prev['s'], cue['s'])
            if abs(mid - pmid) <= dedup_tol or (overlap > 0.35 and (
                prev['o'].casefold() == cue['o'].casefold()
                or overlap >= 0.65 * max(0.1, min(prev['e'] - prev['s'], cue['e'] - cue['s']))
            )):
                merged_t = cue['t'] or prev['t']
                merged_o = cue['o'] if len(cue['o']) >= len(prev['o']) else prev['o']
                result[i] = {
                    's': min(prev['s'], cue['s']),
                    'e': max(prev['e'], cue['e']),
                    'o': merged_o,
                    't': merged_t,
                }
                replaced = True
                break
        if not replaced:
            result.append(cue)
    result.sort(key=lambda c: (c['s'], c['e']))
    if len(result) > MAX_SUBTITLE_CUES:
        result = result[:MAX_SUBTITLE_CUES]
    return result


def normalize_subtitle_doc(doc):
    if not isinstance(doc, dict):
        raise ValueError('字幕缓存数据结构无效。')
    ver = doc.get('v', 1)
    if ver != 1:
        raise ValueError('不支持的字幕缓存版本。')
    cues_raw = doc.get('cues')
    if cues_raw is None:
        cues_raw = []
    if not isinstance(cues_raw, list) or len(cues_raw) > MAX_SUBTITLE_CUES:
        raise ValueError('字幕条目数量超出上限或格式无效。')
    cues = [normalize_cue(c) for c in cues_raw]
    cues.sort(key=lambda c: (c['s'], c['e']))
    coverage = merge_coverage(doc.get('coverage') or [])
    return {
        'v': 1,
        'detected_lang': str(doc.get('detected_lang') or '')[:32],
        'asr_model': str(doc.get('asr_model') or '')[:120],
        'trans_model': str(doc.get('trans_model') or '')[:120],
        'coverage': coverage,
        'cues': cues,
    }


def encode_subtitle_payload(doc):
    normalized = normalize_subtitle_doc(doc)
    raw = json.dumps(normalized, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if len(raw) > MAX_SUBTITLE_RAW_BYTES:
        raise ValueError('字幕缓存体积超出安全上限。')
    return zlib.compress(raw, level=6)


def decode_subtitle_payload(blob):
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        raise ValueError('字幕缓存二进制无效。')
    decomp = zlib.decompressobj()
    try:
        raw = decomp.decompress(blob, MAX_SUBTITLE_RAW_BYTES + 1)
        if len(raw) > MAX_SUBTITLE_RAW_BYTES or decomp.unconsumed_tail:
            raise ValueError('字幕缓存解压体积超出安全上限。')
        tail = decomp.flush(MAX_SUBTITLE_RAW_BYTES - len(raw) + 1)
        raw += tail
        if len(raw) > MAX_SUBTITLE_RAW_BYTES or not decomp.eof:
            raise ValueError('字幕缓存数据不完整或超出上限。')
    except zlib.error as exc:
        raise ValueError('字幕缓存解压失败。') from exc
    try:
        doc = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError('字幕缓存 JSON 解析失败。') from exc
    return normalize_subtitle_doc(doc)


def validate_subtitle_blob(blob):
    decode_subtitle_payload(blob)


def find_cue_at(cues, position):
    """Return the active cue dict at playback position (seconds), or None. Uses O(log N) binary search."""
    if not cues:
        return None
    pos = float(position)
    # cues are sorted by 's'
    lo, hi = 0, len(cues)
    while lo < hi:
        mid = (lo + hi) // 2
        if cues[mid]['s'] <= pos:
            lo = mid + 1
        else:
            hi = mid
    idx = lo - 1
    # Check idx and up to 2 predecessors in case a slightly earlier cue has a longer end time
    best = None
    for j in range(max(0, idx - 2), idx + 1):
        c = cues[j]
        if c['s'] <= pos <= c['e']:
            best = c
    return best


def _srt_ts(seconds):
    ms_total = max(0, int(round(float(seconds) * 1000)))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def _vtt_ts(seconds):
    return _srt_ts(seconds).replace(',', '.')


def format_cue_lines(cue, mode='bilingual'):
    """Return list of display lines for a cue according to display mode."""
    orig = (cue.get('o') or '').strip()
    trans = (cue.get('t') or '').strip()
    if mode == 'off':
        return []
    if mode == 'original':
        return [orig] if orig else ([trans] if trans else [])
    if mode == 'translated':
        return [trans] if trans else ([orig] if orig else [])
    # bilingual: translated Chinese on top, original below (deduplicated if identical)
    if trans and orig and trans.casefold() != orig.casefold():
        return [trans, orig]
    return [trans or orig] if (trans or orig) else []


def export_srt(cues, mode='bilingual'):
    blocks = []
    idx = 1
    for cue in (cues or ()):
        lines = format_cue_lines(cue, mode=mode)
        if not lines:
            continue
        blocks.append(f'{idx}\n{_srt_ts(cue["s"])} --> {_srt_ts(cue["e"])}\n' + '\n'.join(lines))
        idx += 1
    return '\n\n'.join(blocks) + ('\n' if blocks else '')


def export_vtt(cues, mode='bilingual'):
    blocks = ['WEBVTT']
    for cue in (cues or ()):
        lines = format_cue_lines(cue, mode=mode)
        if not lines:
            continue
        blocks.append(f'{_vtt_ts(cue["s"])} --> {_vtt_ts(cue["e"])}\n' + '\n'.join(lines))
    return '\n\n'.join(blocks) + '\n'


def _ass_escape(text):
    return (
        str(text or '')
        .replace('\\', r'\\')
        .replace('{', r'\{')
        .replace('}', r'\}')
        .replace('\n', r'\N')
    )


def _hex_to_ass_bgr(color, default_bgr='D6F6FF'):
    raw = str(color or '').strip().lstrip('#')
    if len(raw) == 6:
        try:
            int(raw, 16)
            return raw[4:6] + raw[2:4] + raw[0:2]
        except ValueError:
            pass
    return default_bgr


def format_ass_overlay(cue, mode='bilingual', style=None):
    """Format a single cue into an libmpv osd-overlay ass-events payload."""
    if not cue or mode == 'off':
        return ''
    st = style or {}
    font_size = max(14, min(64, int(st.get('font_size') or 28)))
    orig_size = max(12, int(round(font_size * 0.78)))
    margin_v = max(8, min(220, int(st.get('bottom_margin') or 42)))
    trans_bgr = _hex_to_ass_bgr(st.get('trans_color'), 'D6F6FF')
    orig_bgr = _hex_to_ass_bgr(st.get('orig_color'), 'E1D5CB')
    lines = format_cue_lines(cue, mode=mode)
    if not lines:
        return ''
    common = (
        rf'\an2\pos(640,{720 - margin_v})'
        r'\fnMicrosoft YaHei UI\bord2.2\shad0.8\3c&H101010&\4c&H000000&\4a&H64&'
    )
    if len(lines) == 2:
        top = rf'{{{common}\fs{font_size}\b1\1c&H{trans_bgr}&}}{_ass_escape(lines[0])}'
        bot = rf'{{\r\fs{orig_size}\b0\1c&H{orig_bgr}&\bord1.8\shad0.6\3c&H101010&}}{_ass_escape(lines[1])}'
        return top + r'\N' + bot
    color = trans_bgr if mode != 'original' else orig_bgr
    return rf'{{{common}\fs{font_size}\b1\1c&H{color}&}}{_ass_escape(lines[0])}'
