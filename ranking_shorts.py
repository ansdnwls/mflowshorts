import json
import math
import subprocess

import production

MAX_FILE = 200 * 1024 * 1024


def render(reader, length, directory):
    header = reader.readline(min(length, 8192))
    if not header.endswith(b'\n'):
        raise ValueError('랭킹 설정을 읽을 수 없습니다.')
    settings = json.loads(header)
    title = label(settings['title'], 24)
    clips = settings['clips']
    if not 1 <= len(clips) <= 5:
        raise ValueError('영상을 1~5개 올려 주세요.')
    sizes = [clip['size'] for clip in clips]
    if any(type(size) is not int or not 0 < size <= MAX_FILE for size in sizes):
        raise ValueError('영상 한 개는 최대 200MB입니다.')
    if sum(sizes) + len(header) != length:
        raise ValueError('영상 파일 크기가 일치하지 않습니다.')
    total = 0
    for index, (clip, size) in enumerate(zip(clips, sizes)):
        source = directory / f'{index}.source'
        with source.open('wb') as output:
            while size:
                chunk = reader.read(min(size, 1024 * 1024))
                if not chunk:
                    raise ValueError('영상 업로드가 중단되었습니다.')
                output.write(chunk)
                size -= len(chunk)
        info = production.probe(source)
        start, end = float(clip['start']), float(clip['end'])
        if not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end <= info['duration'] + 0.001:
            raise ValueError('클립 시작과 끝을 원본 길이 안에서 지정해 주세요.')
        duration = end - start
        total += duration
        if total > 60.001:
            raise ValueError('편집한 영상의 합계는 최대 60초입니다.')
        rank_title = label(clip['title'], 20)
        (directory / 'ranking.ass').write_text(subtitles(title, rank_title, len(clips) - index), encoding='utf-8')
        command = ['-ss', str(start), '-format_whitelist', production.SOURCE_FORMATS,
                   '-protocol_whitelist', 'file', '-i', source.name]
        if not info['audio']:
            command += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
        command += ['-t', str(duration), '-map', '0:v:0',
                    '-map', '0:a:0' if info['audio'] else '1:a:0',
                    '-vf', 'scale=1080:1500:force_original_aspect_ratio=decrease:force_divisible_by=2,'
                           'pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,ass=ranking.ass',
                    '-af', 'apad', '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-ar', '48000', '-ac', '2', f'{index}.mp4']
        ffmpeg(directory, command)
    (directory / 'clips.txt').write_text(
        ''.join(f"file '{index}.mp4'\n" for index in range(len(clips))), encoding='ascii')
    ffmpeg(directory, ['-f', 'concat', '-safe', '1', '-i', 'clips.txt', '-c', 'copy',
                       '-movflags', '+faststart', 'ranking.mp4'])
    return directory / 'ranking.mp4'


def label(value, limit):
    value = ' '.join(value.split())
    if not 1 <= len(value) <= limit:
        raise ValueError(f'제목은 1~{limit}자로 입력해 주세요.')
    return production.ass_text(value)


def ffmpeg(directory, arguments):
    try:
        subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
                        *arguments], cwd=directory, capture_output=True, check=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('랭킹 영상 렌더링에 실패했습니다. FFmpeg 설치와 원본 파일을 확인해 주세요.') from exc


def subtitles(title, rank_title, rank):
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Title,Malgun Gothic,42,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,3,0,8,48,48,48,1
Style: Rank,Malgun Gothic,46,&H0000E5FF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,3,0,8,48,48,115,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:01:01.00,Title,,0,0,0,,{title}
Dialogue: 0,0:00:00.00,0:01:01.00,Rank,,0,0,0,,{rank_title} {rank}위
"""
