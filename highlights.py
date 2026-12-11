"""Highlight candidates without an AI key: per-second motion and loudness from FFmpeg.

Each second of the source gets a score from how much the picture changes (frame difference)
and how loud the original audio is. The best windows of the requested length (18~25 s by
default) are returned so a person can pick one; nothing is applied automatically. This is a
heuristic: busy menus or loud cutscenes can score high, quiet clutch moments can score low.
"""
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

import production

MIN_LENGTH, MAX_LENGTH, DEFAULT_LENGTH = 18, 25, 22
MOTION_WEIGHT, AUDIO_WEIGHT = 0.6, 0.4
SILENCE_DB = -70.0
_TIME = re.compile(r'pts_time:([0-9.]+)')


def _ffmpeg_metadata(args, key):
    """Run FFmpeg with a metadata=print filter and return [(seconds, value)] for key."""
    result = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-nostdin', *args, '-f', 'null', '-'],
                            capture_output=True, timeout=900)
    if result.returncode:
        raise ValueError('하이라이트 분석 중 FFmpeg 오류가 났습니다.')
    rows, at = [], None
    for line in result.stderr.decode('utf-8', errors='replace').splitlines():
        match = _TIME.search(line)
        if match:
            at = float(match.group(1))
            continue
        if key + '=' in line and at is not None:
            raw = line.split(key + '=', 1)[1].strip()
            try:
                value = float(raw)
            except ValueError:
                value = SILENCE_DB if '-inf' in raw else None
            if value is not None and math.isfinite(value):
                rows.append((at, value))
    return rows


def per_second(path, has_audio=True):
    """Motion (mean frame difference, 0~255) and loudness (RMS dBFS) for every whole second."""
    motion = _ffmpeg_metadata(['-i', str(path), '-an', '-vf',
                               'fps=5,scale=320:-2,format=gray,tblend=all_mode=difference,'
                               'signalstats,metadata=print:key=lavfi.signalstats.YAVG'],
                              'lavfi.signalstats.YAVG')
    loud = []
    if has_audio:
        loud = _ffmpeg_metadata(['-i', str(path), '-vn', '-af',
                                 'aresample=8000,asetnsamples=8000,astats=metadata=1:reset=1,'
                                 'ametadata=print:key=lavfi.astats.Overall.RMS_level'],
                                'lavfi.astats.Overall.RMS_level')
    seconds = {}
    for at, value in motion:
        seconds.setdefault(int(at), [[], []])[0].append(value)
    for at, value in loud:
        seconds.setdefault(int(at), [[], []])[1].append(max(SILENCE_DB, value))
    if not seconds:
        return []
    last = max(seconds)
    rows = []
    for second in range(last + 1):
        moves, levels = seconds.get(second, [[], []])
        rows.append({'t': second,
                     'motion': sum(moves) / len(moves) if moves else 0.0,
                     'audio': max(levels) if levels else SILENCE_DB})
    return rows


def _normalize(values):
    ordered = sorted(values)
    # Robust range: ignore the top/bottom 5 % so a single flash or pop does not flatten the rest.
    low = ordered[int(len(ordered) * 0.05)]
    high = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    if high - low < 1e-9:
        return [0.0 for _ in values]
    return [min(1.0, max(0.0, (v - low) / (high - low))) for v in values]


def score(rows):
    """Per-second 0~1 scores. Without audio, motion alone decides."""
    if not rows:
        return []
    motion = _normalize([r['motion'] for r in rows])
    has_audio = any(r['audio'] > SILENCE_DB for r in rows)
    audio = _normalize([r['audio'] for r in rows]) if has_audio else [0.0] * len(rows)
    weights = (MOTION_WEIGHT, AUDIO_WEIGHT) if has_audio else (1.0, 0.0)
    return [weights[0] * m + weights[1] * a for m, a in zip(motion, audio)]


def windows(scores, length, count=3, lead_in=2):
    """Best non-overlapping windows. A window starts up to lead_in seconds before its peak build-up."""
    total = len(scores)
    if total == 0:
        return []
    if total <= length:
        return [{'start': 0, 'duration': total, 'score': sum(scores) / total, 'peak': scores.index(max(scores))}]
    sums = [sum(scores[i:i + length]) for i in range(total - length + 1)]
    order = sorted(range(len(sums)), key=lambda i: (-sums[i], i))
    picked = []
    for start in order:
        # Back up a little so the action is set up, unless that drops a stronger second.
        shifted = max(0, start - lead_in)
        if sum(scores[shifted:shifted + length]) < sums[start] * 0.97:
            shifted = start
        if any(abs(shifted - p['start']) < length * 0.75 for p in picked):
            continue
        part = scores[shifted:shifted + length]
        picked.append({'start': shifted, 'duration': length, 'score': sum(part) / length,
                       'peak': shifted + part.index(max(part))})
        if len(picked) == count:
            break
    # Weak leftovers (less than half the best window) are noise, not highlights.
    return [w for w in picked if w['score'] >= picked[0]['score'] * 0.5] if picked else picked


def _cache_path(p, length):
    # Keyed by the whole source record so a re-upload never reuses old scores.
    digest = hashlib.sha256(json.dumps(p['document']['source'], sort_keys=True).encode()).hexdigest()[:16]
    return production.PROJECT_ROOT / p['id'] / f'highlights-{digest}-{length}.json'


def suggest(project_id, length=DEFAULT_LENGTH, count=3):
    p = production.project(project_id)
    source = p['document'].get('source')
    if not source:
        raise ValueError('원본 영상을 먼저 업로드하세요.')
    try:
        length = int(round(float(length)))
    except (TypeError, ValueError):
        raise ValueError('하이라이트 길이는 숫자로 입력하세요.') from None
    if not MIN_LENGTH <= length <= MAX_LENGTH:
        raise ValueError(f'하이라이트 길이는 {MIN_LENGTH}~{MAX_LENGTH}초입니다.')
    return ranked(project_id, length, count)


def ranked(project_id, length, count=3):
    """Candidates of any whole-second length (combo pieces are shorter than a whole Short)."""
    p = production.project(project_id)
    source = p['document'].get('source')
    if not source:
        raise ValueError('원본 영상을 먼저 업로드하세요.')
    length = max(1, int(length))
    cache = _cache_path(p, length)
    if cache.is_file():
        return json.loads(cache.read_text(encoding='utf-8'))
    path = production.PROJECT_ROOT / p['id'] / source['filename']
    rows = per_second(path, source.get('audio', True))
    if not rows:
        raise ValueError('원본에서 프레임을 읽지 못했습니다.')
    scores = score(rows)
    picks = windows(scores, length, count)
    duration = float(source.get('duration') or len(rows))
    candidates = []
    for rank, pick in enumerate(picks, 1):
        span = rows[pick['start']:pick['start'] + pick['duration']]
        loud = [r['audio'] for r in span if r['audio'] > SILENCE_DB]
        candidates.append({
            'rank': rank,
            'start': float(pick['start']),
            'duration': round(min(float(pick['duration']), duration - pick['start']), 1),
            'peak': float(pick['peak']),
            'score': round(pick['score'] * 100),
            'motion': round(sum(r['motion'] for r in span) / len(span), 1),
            'audio_db': round(max(loud), 1) if loud else None,
        })
    result = {'length': length, 'method': 'motion+audio' if source.get('audio', True) else 'motion',
              'candidates': candidates,
              'timeline': [round(s, 3) for s in scores]}
    cache.write_text(json.dumps(result), encoding='utf-8')
    return result
