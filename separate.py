"""Keep part of the source sound under a Korean dub.

Engine 'effects' (default when installed; JIN 2026-12-12: "only the sound effects stay") splits the
sound into speech / music / effects with BandIt (scripts/sfx_separate.py, installed by
scripts\\install_voice_separator.cmd; place in data/sfx-path.json) and keeps only the effects, so
neither voices nor anybody's music come through.

Engine 'demucs' (AI, NVIDIA GPU recommended) runs Demucs htdemucs in its own Python, installed by
scripts\\install_voice_separator.cmd; its place is in data/demucs-path.txt or MFLOW_DEMUCS_PYTHON.
Engine 'simple' needs nothing: it removes what sits in the middle of a stereo mix (where speech
usually is) and keeps the low end. It is rough and cannot work on mono sound.

The result is one WAV over the whole source, in source time, stored as audio/background.wav.
The mixer cuts it with the same cuts as the original sound.
"""
import json
import re
import os
import subprocess
import tempfile
import threading
import traceback
from pathlib import Path

import audio_mixer
import production

ROOT = Path(__file__).parent
POINTER = ROOT / 'data/demucs-path.txt'
SFX_POINTER = ROOT / 'data/sfx-path.json'
SFX_SCRIPT = ROOT / 'scripts/sfx_separate.py'
FILE = 'background.wav'
META = 'background.json'
MAX_SOURCE = 30 * 60
JOBS = {}
JOBS_LOCK = threading.Lock()
ENGINE_NAMES = {'effects': 'AI 효과음만 남기기 (목소리·음악 제거)', 'demucs': 'AI 목소리만 빼기 (음악은 남음)',
                'simple': '간이 분리 (가운데 소리 빼기, 음악은 남음)'}
# Same start as the mixer's original branch: audio padded from pts 0, so stem time == source time.
ALIGN = 'aresample=async=1:first_pts=0'


def demucs_python():
    """Python that can run demucs, or None."""
    value = os.environ.get('MFLOW_DEMUCS_PYTHON', '').strip()
    if not value and POINTER.is_file():
        try:
            value = POINTER.read_text(encoding='utf-8-sig').strip()
        except OSError:
            value = ''
    if value and Path(value).is_file():
        return Path(value)
    return None


def sfx_tool():
    """{python, msst, checkpoint, config} for the effects engine, or None."""
    try:
        data = json.loads(SFX_POINTER.read_text(encoding='utf-8-sig')) if SFX_POINTER.is_file() else {}
    except (OSError, ValueError):
        data = {}
    for key in ('python', 'msst', 'checkpoint', 'config'):
        value = os.environ.get('MFLOW_SFX_' + key.upper()) or data.get(key)
        if not value or not Path(value).exists():
            return None
        data[key] = value
    return data


def engines():
    return [name for name, ready in (('effects', bool(sfx_tool())), ('demucs', bool(demucs_python())),
                                     ('simple', True)) if ready]


def engine():
    return engines()[0]


def paths(p):
    directory = production.audio_directory(p)
    return directory / FILE, directory / META


def info(p):
    """Metadata of the stem when it matches the current source, else None."""
    stem, meta = paths(p)
    try:
        data = json.loads(meta.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not stem.is_file() or data.get('source') != p['document'].get('source', {}).get('filename'):
        return None
    return data


def stem_path(p):
    return paths(p)[0] if info(p) else None


def probe_channels(path):
    result = subprocess.run(
        ['ffprobe', '-v', 'error', *audio_mixer.input_args(path, production.SOURCE_FORMATS),
         '-select_streams', 'a:0', '-show_entries', 'stream=channels:format=duration', '-of', 'json'],
        capture_output=True, check=True, timeout=180,
    )
    data = json.loads(result.stdout)
    return int(data['streams'][0].get('channels') or 1), float(data['format'].get('duration') or 0)


def extract(source, output, rate=44100):
    subprocess.run(
        [*audio_mixer.COMMAND, '-loglevel', 'error', *audio_mixer.input_args(source, production.SOURCE_FORMATS),
         '-map', '0:a:0', '-vn', '-af', ALIGN, '-ac', '2', '-ar', str(rate), '-c:a', 'pcm_s16le', str(output)],
        capture_output=True, check=True, timeout=600,
    )


def error_line(stderr):
    """The most telling line of a crashed tool's stderr (the exception line, not a trailing '^')."""
    lines = [line.strip() for line in stderr.decode('utf-8', 'replace').splitlines() if line.strip()]
    for line in reversed(lines):
        if re.match(r'^[\w.]*(Error|Exception|Exit)\b', line) or re.match(r'^[\w.]+(Error|Exception):', line):
            return line[:200]
    meaningful = [line for line in lines if set(line) - set('^~ ')]
    return (meaningful[-1] if meaningful else '')[:200]


def run_demucs(python, wav, folder, log=None):
    command = [str(python), '-m', 'demucs.separate', '--two-stems', 'vocals', '-n', 'htdemucs',
               '--clip-mode', 'clamp', '-o', str(folder), '--filename', '{stem}.{ext}', str(wav)]
    result = subprocess.run(command, capture_output=True, timeout=3600,
                            env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    if log:
        Path(log).write_bytes(result.stdout[-20000:] + b'\n' + result.stderr[-20000:])
    found = sorted(Path(folder).rglob('no_vocals.wav'))
    if result.returncode or not found:
        raise ValueError(f'AI 음성 분리가 실패했어요. {error_line(result.stderr)} (data/projects/…/audio/separate.log 확인)')
    return found[0]


def simple_filter():
    # side = L-R (anything panned to the middle, usually speech, cancels out); add back the low end of
    # the middle so drums and bass are not lost. Speech has little energy under ~140 Hz.
    # The side goes to both channels in the same phase: L-R / R-L would cancel on a mono phone speaker.
    return ('[0:a]' + ALIGN + ',asplit[a][b];'
            '[a]pan=stereo|c0=0.7*c0-0.7*c1|c1=0.7*c0-0.7*c1[side];'
            '[b]pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0+0.5*c1,lowpass=f=140,lowpass=f=140[low];'
            '[side][low]amix=inputs=2:normalize=0[out]')


def separate_now(project_id, engine_name=None, log=None):
    p = production.project(project_id)
    doc = p['document']
    if not doc.get('source', {}).get('audio'):
        raise ValueError('원본에 소리가 없어요.')
    source = production.asset(project_id, 'source')
    try:
        channels, length = probe_channels(source)
    except (subprocess.SubprocessError, ValueError, KeyError, IndexError, OSError):
        # A slow disk or a virus scan can stall ffprobe; the upload already recorded the length.
        channels, length = 2, float(doc['source'].get('duration') or 0)
    if length > MAX_SOURCE:
        raise ValueError('원본이 30분보다 길어요. 필요한 부분만 잘라서 가져오세요.')
    engine_name = engine_name or engine()
    stem, meta = paths(p)
    stem.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='mflow-separate-') as scratch:
        scratch = Path(scratch)
        if engine_name == 'effects':
            tool = sfx_tool()
            if not tool:
                raise ValueError('효과음 분리가 설치되지 않았어요. scripts\\install_voice_separator.cmd 를 실행하세요.')
            wav = scratch / 'source.wav'
            extract(source, wav)
            result = scratch / 'effects.wav'
            done = subprocess.run([tool['python'], str(SFX_SCRIPT), '--msst', tool['msst'], '--checkpoint', tool['checkpoint'],
                                   '--config', tool['config'], str(wav), str(result)],
                                  capture_output=True, timeout=3600, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
            (stem.parent / 'separate.log').write_bytes(done.stdout[-20000:] + b'\n' + done.stderr[-20000:])
            if done.returncode or not result.is_file():
                raise ValueError(f'효과음 분리가 실패했어요. {error_line(done.stderr)} (프로젝트 audio\\separate.log 확인)')
            args = ['-i', str(result)]
            graph = ['-af', 'aresample=48000']
        elif engine_name == 'demucs':
            python = demucs_python()
            if not python:
                raise ValueError('AI 음성 분리가 설치되지 않았어요. scripts\\install_voice_separator.cmd 를 실행하세요.')
            wav = scratch / 'source.wav'
            extract(source, wav)
            result = run_demucs(python, wav, scratch / 'out', log or stem.parent / 'separate.log')
            args = ['-i', str(result)]
            graph = ['-af', 'aresample=48000']
        elif engine_name == 'simple':
            if channels < 2:
                raise ValueError('원본 소리가 모노라 간이 분리를 할 수 없어요. AI 분리(scripts\\install_voice_separator.cmd)를 설치하세요.')
            args = audio_mixer.input_args(source, production.SOURCE_FORMATS)
            graph = ['-filter_complex', simple_filter(), '-map', '[out]']
        else:
            raise ValueError('분리 방식을 확인하세요.')
        # Write next to the target: os.replace cannot move a file from the temp drive (C:) to F:.
        partial = stem.with_name('background.partial.wav')
        subprocess.run([*audio_mixer.COMMAND, '-loglevel', 'error', *args, *graph, '-ar', '48000', '-ac', '2',
                        '-c:a', 'pcm_s16le', str(partial)], capture_output=True, check=True, timeout=600)
        try:
            os.replace(partial, stem)
        finally:
            partial.unlink(missing_ok=True)
    data = {'engine': engine_name, 'source': doc['source'].get('filename'), 'created_at': production.now()}
    meta.write_text(json.dumps(data), encoding='utf-8')
    return data


def state(project_id):
    p = production.project(project_id)
    with JOBS_LOCK:
        job = dict(JOBS.get(project_id) or {})
    mix = p['document'].get('audio_mix') or {}
    return {'engine': engine(), 'engine_name': ENGINE_NAMES[engine()], 'ai': bool(demucs_python()),
            'effects': bool(sfx_tool()), 'engines': [{'id': e, 'name': ENGINE_NAMES[e]} for e in engines()],
            'ready': info(p), 'job': job or None, 'background_volume': mix.get('background_volume', 0)}


def set_job(project_id, status, message):
    with JOBS_LOCK:
        JOBS[project_id] = {'status': status, 'message': message}


def use(project_id, volume):
    """Put the stem on the mix at this volume instead of the original sound (0 takes it off)."""
    p = production.project(project_id)
    volume = audio_mixer.number(volume, 0, 100)
    if volume and not info(p):
        raise ValueError('먼저 배경음을 분리하세요.')
    mix = dict(p['document'].get('audio_mix') or {'source_volume': 100})
    mix['background_volume'] = volume
    if volume:
        mix['source_volume'] = 0  # the stem replaces the original sound; both together would double it
    production.update_project({'id': project_id, 'audio_mix': mix})
    return state(project_id)


def keep_background(project_id, volume=100, only_effects=True):
    """Separate (if needed) and put the stem under the dub. Returns the engine used, or None.

    only_effects: use nothing but the effects engine (no voices, no music); without it installed
    the dub simply has no original sound.
    """
    p = production.project(project_id)
    if not p['document'].get('source', {}).get('audio'):
        return None
    if only_effects and not sfx_tool():
        return None
    try:
        data = info(p)
        if not data or (only_effects and data.get('engine') != 'effects'):
            data = separate_now(project_id, 'effects' if only_effects else None)
    except (ValueError, OSError, subprocess.SubprocessError):
        traceback.print_exc()
        return None
    use(project_id, volume)
    return data['engine']


def start(project_id, engine_name=None, volume=100, worker=None):
    p = production.project(project_id)
    if p['status'] == 'rendering':
        raise ValueError('렌더링이 끝난 뒤 분리하세요.')
    if not p['document'].get('source', {}).get('audio'):
        raise ValueError('원본에 소리가 없어요.')
    engine_name = engine_name or engine()
    if engine_name not in ENGINE_NAMES:
        raise ValueError('분리 방식을 확인하세요.')
    with JOBS_LOCK:
        if (JOBS.get(project_id) or {}).get('status') == 'running':
            raise ValueError('이미 배경음을 분리하고 있어요.')
        wait = '그래픽카드로 1분 안팎' if engine_name == 'demucs' else '몇 초'
        JOBS[project_id] = {'status': 'running', 'message': f'목소리를 빼고 배경음만 남기는 중이에요 ({ENGINE_NAMES[engine_name]}, {wait} 걸려요).'}

    def run():
        try:
            data = separate_now(project_id, engine_name)
            use(project_id, volume)
            set_job(project_id, 'done', f'배경음을 남겼어요 ({ENGINE_NAMES[data["engine"]]}). 원본 목소리는 0%로 두고 재생해 보세요.')
        except ValueError as exc:
            set_job(project_id, 'error', str(exc))
        except Exception:
            traceback.print_exc()
            set_job(project_id, 'error', '배경음 분리 중 오류가 났어요. 서버 창의 오류를 확인하세요.')

    (worker or (lambda f: threading.Thread(target=f, daemon=True).start()))(run)
    return state(project_id)
