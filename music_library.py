"""Licensed background music from the music/ folder (JIN's rule: other people's music is replaced).

Put tracks you are allowed to use (YouTube Studio Audio Library, your own, CC0) into mood folders:
music/긴장, music/웃김, music/감동, music/잔잔, music/신남 (anything else counts as '기타').
If a track needs attribution, put the text YouTube shows in a .txt file with the same name
(song.mp3 + song.txt); it is added to the upload description when the track is used.
"""
import hashlib
import os
import random
import shutil
import subprocess
import time
from pathlib import Path

import audio_mixer
import production

AUDIO = {'.mp3', '.wav', '.m4a', '.aac', '.ogg', '.flac'}
MOODS = ('긴장', '웃김', '감동', '잔잔', '신남')
OTHER = '기타'
AUDIO_LIBRARY = 'https://studio.youtube.com/channel/UC/music'
VOLUME = 30
RECENT_DAYS = 3  # Downloads files newer than this are offered for import
PARTIAL = ('.crdownload', '.part', '.tmp', '.download')
_DURATIONS = {}


def folder():
    return Path(os.environ.get('MFLOW_MUSIC_DIR') or Path(__file__).parent / 'music')


def duration(path):
    key = (str(path), path.stat().st_mtime_ns)
    if key not in _DURATIONS:
        result = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0',
                                 str(path)], capture_output=True, timeout=60)
        try:
            _DURATIONS[key] = round(float(result.stdout.decode().strip()), 3)
        except ValueError:
            _DURATIONS[key] = 0.0
    return _DURATIONS[key]


def tracks():
    root = folder()
    if not root.is_dir():
        return []
    found = []
    for path in sorted(root.rglob('*')):
        if path.suffix.lower() not in AUDIO or not path.is_file():
            continue
        relative = path.relative_to(root)
        if len(relative.parts) > 3:
            continue
        mood = relative.parts[0] if len(relative.parts) > 1 and relative.parts[0] in MOODS else OTHER
        note = path.with_suffix('.txt')
        try:
            attribution = note.read_text(encoding='utf-8-sig').strip()[:500] if note.is_file() else ''
        except (OSError, UnicodeDecodeError):
            attribution = ''
        length = duration(path)
        if length <= 0:
            continue
        found.append({'id': hashlib.sha1(relative.as_posix().encode()).hexdigest()[:16], 'name': path.stem[:120],
                      'mood': mood, 'duration': length, 'attribution': attribution, 'path': path})
    return found


def downloads_folder():
    return Path(os.environ.get('MFLOW_DOWNLOADS_DIR') or Path.home() / 'Downloads')


def from_audio_library(path):
    """Windows marks browser downloads with a Zone.Identifier stream naming the page they came from."""
    try:
        with open(str(path) + ':Zone.Identifier', encoding='utf-8', errors='replace') as stream:
            mark = stream.read(4000)
    except OSError:
        return False
    return 'studio.youtube.com' in mark


def downloads():
    """Audio files the browser saved to Downloads in the last few days (Audio Library "오프라인 저장")."""
    root = downloads_folder()
    if not root.is_dir():
        return []
    cutoff = time.time() - RECENT_DAYS * 86400
    found = []
    for path in root.iterdir():
        try:
            if (path.is_file() and path.suffix.lower() in AUDIO and not path.name.lower().endswith(PARTIAL)
                    and path.stat().st_mtime >= cutoff and path.stat().st_size > 0):
                found.append({'file': path.name, 'name': path.stem[:120], 'mtime': path.stat().st_mtime,
                              'audio_library': from_audio_library(path)})
        except OSError:
            continue
    return sorted(found, key=lambda item: -item['mtime'])[:20]


def import_download(file_name, mood, attribution=''):
    """Move one file from Downloads into music/<mood>/ (+ attribution .txt). Returns the new track."""
    source = downloads_folder() / Path(str(file_name)).name
    if Path(str(file_name)).name != str(file_name) or source.suffix.lower() not in AUDIO or not source.is_file():
        raise ValueError('다운로드 폴더에서 그 곡을 찾을 수 없어요. 새로고침해 보세요.')
    mood = mood if mood in MOODS else OTHER
    target_dir = folder() / mood if mood in MOODS else folder()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / source.name
    number = 2
    while target.exists():
        target = target_dir / f'{source.stem} ({number}){source.suffix}'
        number += 1
    shutil.move(str(source), str(target))
    attribution = str(attribution or '').strip()[:500]
    if attribution:
        target.with_suffix('.txt').write_text(attribution + '\n', encoding='utf-8')
    relative = target.relative_to(folder()).as_posix()
    track = next((t for t in tracks() if t['path'] == target), None)
    if not track:
        raise ValueError(f'{relative} 로 옮겼지만 오디오로 읽지 못했어요. 파일이 다 받아졌는지 확인하세요.')
    return {k: v for k, v in track.items() if k != 'path'}


def state():
    return {'folder': str(folder()), 'library_url': AUDIO_LIBRARY, 'moods': list(MOODS) + [OTHER],
            'tracks': [{k: v for k, v in t.items() if k != 'path'} for t in tracks()],
            'downloads_folder': str(downloads_folder()), 'downloads': downloads()}


def use(project_id, track_id, volume=VOLUME):
    """Put one library track on the music track from 0 s, ducked under the voice."""
    track = next((t for t in tracks() if t['id'] == str(track_id)), None)
    if not track:
        raise ValueError('배경음악을 찾을 수 없어요. music 폴더를 확인하세요.')
    p = production.project(project_id)
    if p['status'] == 'rendering':
        raise ValueError('렌더링이 끝난 뒤 배경음악을 바꾸세요.')
    volume = audio_mixer.number(volume, 0, 100)
    path = track['path']
    with path.open('rb') as stream:
        audio = audio_mixer.upload(production.audio_directory(p), stream, path.stat().st_size)
    doc = p['document']
    mix = dict(doc.get('audio_mix') or {'source_volume': 100})
    mix['music'] = {'volume': volume, 'muted': False,
                    'clip': {**audio, 'in': 0, 'out': audio['duration'], 'at': 0, 'name': f"배경음악: {track['name']}"}}
    mix['duck'] = {'enabled': True, 'reduction': 75}
    changes = {'id': project_id, 'audio_mix': mix}
    if track['attribution'] and track['attribution'] not in doc.get('post_caption', ''):
        changes['post_caption'] = (doc.get('post_caption', '').rstrip() + '\n\n배경음악: ' + track['attribution']).strip()[:5000]
    production.update_project(changes)
    return {'message': f"배경음악 '{track['name']}'을(를) 깔았어요. 목소리가 나올 때는 자동으로 작아져요.", 'track': track['name']}


def remove(project_id):
    p = production.project(project_id)
    mix = dict(p['document'].get('audio_mix') or {'source_volume': 100})
    mix['music'] = {'volume': VOLUME, 'muted': False}
    production.update_project({'id': project_id, 'audio_mix': mix})
    return {'message': '배경음악을 뺐어요.'}


def auto(project_id, mood):
    """A random track of this mood (any track if the mood folder is empty). None when music/ is empty."""
    found = tracks()
    if not found:
        return None
    pool = [t for t in found if t['mood'] == mood] or found
    return use(project_id, random.choice(pool)['id'])
