"""Several CC videos -> one Short made of their best moments (3 highlights by default).

Each chosen video is imported as its own project (so it stays editable), the strongest
non-overlapping pieces are picked per video, and the pieces are joined into one 16:9 source
file for a new project. That project then goes through the normal editor/render path, with
one cut per piece and every original author credited.
"""
import json
import subprocess
import tempfile
import threading
import time
import traceback
import uuid
from pathlib import Path

import cc_library
import highlights
import production

PIECES = 3
PIECE_DEFAULT, PIECE_MIN, PIECE_MAX = 8, 4, 15
MAX_VIDEOS = 5
WIDTH, HEIGHT, FPS = 1920, 1080, 30
JOBS = {}
LOCK = threading.Lock()


def plan(per_video, pieces=PIECES):
    """Round-robin over the videos' ranked candidates: [(video_index, candidate)] in video order.

    Strongest first from every video, then second picks, until `pieces` are taken. The result keeps
    the order the videos were chosen in (the person's order is the story order).
    """
    chosen, depth = [], 0
    while len(chosen) < pieces and any(depth < len(c) for c in per_video):
        for index, candidates in enumerate(per_video):
            if depth < len(candidates) and len(chosen) < pieces:
                chosen.append((index, candidates[depth]))
        depth += 1
    return sorted(chosen, key=lambda item: (item[0], item[1]['start']))


def piece_filter(index, start, length, audio):
    video = (f'[{index}:v:0]trim=start={start:.3f}:duration={length:.3f},setpts=PTS-STARTPTS,'
             f'scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,'
             f'pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={FPS},format=yuv420p[v{index}]')
    if audio:
        sound = (f'[{index}:a:0]atrim=start={start:.3f}:duration={length:.3f},asetpts=PTS-STARTPTS,'
                 f'aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={length:.3f}[a{index}]')
    else:
        sound = f'anullsrc=r=48000:cl=stereo,atrim=duration={length:.3f}[a{index}]'
    return [video, sound]


def join(pieces, output):
    """pieces: [(path, start, length, has_audio)] -> one H.264/AAC file, pieces back to back."""
    args, filters = [], []
    for index, (path, start, length, audio) in enumerate(pieces):
        args += ['-i', str(path)]
        filters += piece_filter(index, start, length, audio)
    streams = ''.join(f'[v{i}][a{i}]' for i in range(len(pieces)))
    filters.append(f'{streams}concat=n={len(pieces)}:v=1:a=1[v][a]')
    subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-y', '-loglevel', 'error', *args,
                    '-filter_complex', ';'.join(filters), '-map', '[v]', '-map', '[a]',
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-c:a', 'aac', '-b:a', '192k',
                    '-movflags', '+faststart', str(output)],
                   capture_output=True, check=True, timeout=900)


def credit(channels):
    names = list(dict.fromkeys(c for c in channels if c))
    line = production.credit_line(' · '.join(names))
    suffix = ' (CC BY)'
    return line[:60 - len(suffix)].rstrip() + suffix if line else ''


def caption(videos):
    parts = ['여러 크리에이티브 커먼즈(CC BY) 영상의 장면을 골라 이어 붙이고 자막·제목을 더해 세로 영상으로 편집했습니다.']
    for number, video in enumerate(videos, 1):
        parts.append(f"[{number}] {video['title']} / {video['channel']} / {cc_library.watch_url(video['id'])}")
    parts.append(f'라이선스: 크리에이티브 커먼즈 저작자 표시(CC BY 3.0) {cc_library.CC_BY}')
    return '\n'.join(parts)[:5000]


def set_job(ident, **values):
    with LOCK:
        JOBS[ident] = {**JOBS.get(ident, {}), **values, 'updated_at': time.time()}


def jobs():
    with LOCK:
        return sorted((dict(job) for job in JOBS.values()), key=lambda j: -j['created_at'])[:20]


def start(data, youtube, worker, python, spawn=True):
    ids = data.get('video_ids')
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_VIDEOS or len(set(map(str, ids))) != len(ids):
        raise ValueError(f'합칠 영상을 1~{MAX_VIDEOS}개 고르세요.')
    mode = data.get('mode', 'auto')
    if mode not in ('auto', 'editor'):
        raise ValueError('만들기 방식을 다시 선택하세요.')
    try:
        piece = float(data.get('piece', PIECE_DEFAULT))
    except (TypeError, ValueError):
        piece = -1
    if not PIECE_MIN <= piece <= PIECE_MAX:
        raise ValueError(f'장면 하나의 길이는 {PIECE_MIN}~{PIECE_MAX}초예요.')
    ai = data.get('ai') is True
    if ai and mode == 'auto':
        import gemini_ai
        if not gemini_ai.configured():
            raise ValueError('Gemini 더빙에는 GEMINI_API_KEY가 필요해요.')
    videos = [cc_library.verify(str(i), youtube) for i in ids]
    channel_id = str(data.get('channel_id', ''))
    projects = []
    for video in videos:
        result = cc_library.start({'video_id': video['id'], 'channel_id': channel_id, 'mode': 'editor'},
                                  youtube, worker, python, spawn=False)
        projects.append(result['project_id'])
    ident = uuid.uuid4().hex
    set_job(ident, id=ident, status='running', mode=mode, created_at=time.time(), project_id=None,
            titles=[v['title'] for v in videos], message=f'원본 {len(videos)}개를 받는 중이에요.')
    args = (ident, videos, projects, channel_id, round(piece, 1), mode, ai and mode == 'auto')
    if spawn:
        threading.Thread(target=run, args=args, daemon=True).start()
    return {'id': ident, 'status': 'running', 'message': JOBS[ident]['message']}


def run(ident, videos, projects, channel_id, piece, mode, ai, wait=cc_library.wait_import, automate=None):
    try:
        ready = []
        for video, project_id in zip(videos, projects):
            record = wait(project_id)
            if record.get('status') == 'imported':
                ready.append((video, project_id))
        if not ready:
            return set_job(ident, status='error', message='원본을 하나도 받지 못했어요. 각 영상의 편집기에서 원인을 확인하세요.')
        set_job(ident, message='영상마다 가장 센 장면을 찾는 중이에요.')
        length = max(1, int(round(piece)))
        per_video = []
        for _, project_id in ready:
            try:
                found = highlights.ranked(project_id, length, PIECES)['candidates']
            except (ValueError, OSError):
                found = []
            total = float(production.project(project_id)['document']['source'].get('duration') or 0)
            per_video.append(found or [{'start': 0.0, 'duration': min(piece, total)}])
        picks = plan(per_video)
        pieces, used, notes = [], [], []
        for index, candidate in picks:
            video, project_id = ready[index]
            doc = production.project(project_id)['document']
            total = float(doc['source'].get('duration') or 0)
            start = max(0.0, min(float(candidate['start']), total - 1))
            span = round(min(piece, total - start), 3)
            if span < 1:
                continue
            pieces.append((production.asset(project_id, 'source'), start, span, bool(doc['source'].get('audio'))))
            used.append(video)
            notes.append(f"{video['channel']} {cc_library.watch_url(video['id'])} {start:.1f}~{start + span:.1f}초")
        set_job(ident, message=f'장면 {len(pieces)}개를 이어 붙이는 중이에요.')
        unique = list({v['id']: v for v in used}.values())
        title = ('[모음] ' + ' + '.join(v['title'][:20] for v in unique))[:100]
        project_id = production.create_project({'title': title, 'channel_id': channel_id})
        set_job(ident, project_id=project_id)
        with tempfile.TemporaryDirectory(prefix='mflow-combo-') as scratch:
            output = Path(scratch) / 'combo.mp4'
            join(pieces, output)
            with output.open('rb') as stream:
                production.upload(project_id, stream, output.stat().st_size)
        cuts, at = [], 0.0
        for _, _, span, _ in pieces:
            cuts.append({'start': round(at, 3), 'end': round(at + span, 3)})
            at += span
        doc = production.project(project_id)['document']
        total = round(at, 3)
        production.update_project({
            'id': project_id, 'credit': credit(v['channel'] for v in unique), 'post_caption': caption(unique),
            'context': ('CC BY 원본 장면 순서: ' + ' / '.join(notes))[:2000],
            'clips': cuts, 'settings': {**doc['settings'], 'start': 0, 'duration': min(total, 60)}})
        if mode == 'editor':
            return set_job(ident, status='done', message=f'장면 {len(pieces)}개를 합친 프로젝트를 만들었어요. 편집기에서 다듬으세요.')
        if ai:
            set_job(ident, message='Gemini가 한국어 자막·음성을 만드는 중이에요.')
            if automate is None:
                import gemini_ai
                automate = gemini_ai.automate
            automate(project_id)
        production.approve(project_id)
        set_job(ident, message='합친 쇼츠를 렌더링하는 중이에요.')
        result = production.start_render(project_id)
        set_job(ident, status='rendering' if result.get('status') != 'completed' else 'done',
                message='합친 쇼츠를 렌더링하는 중이에요.' if result.get('status') != 'completed' else '합친 쇼츠가 완성됐어요.')
    except ValueError as exc:
        set_job(ident, status='error', message=str(exc) + ' 편집기에서 이어서 만들 수 있어요.')
    except Exception:
        traceback.print_exc()
        set_job(ident, status='error', message='하이라이트 합치기 중 오류가 났어요. 서버 창의 오류를 확인하세요.')


def sync():
    """Turn 'rendering' jobs into done/error once the render worker finishes."""
    with LOCK:
        waiting = [j for j in JOBS.values() if j['status'] == 'rendering' and j.get('project_id')]
    for job in waiting:
        try:
            status = production.project(job['project_id'])['status']
        except ValueError:
            set_job(job['id'], status='error', message='프로젝트가 삭제됐어요.')
            continue
        if status == 'completed':
            set_job(job['id'], status='done', message='합친 쇼츠가 완성됐어요.')
        elif status == 'error':
            set_job(job['id'], status='error', message='렌더링에 실패했어요. 편집기에서 메시지를 확인하세요.')
