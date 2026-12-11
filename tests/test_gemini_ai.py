import base64
import json
import math
import shutil
import struct
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import app
import cc_library
import gemini_ai
import narration
import production

FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


def gemini_body(data):
    return json.dumps({'candidates': [{'content': {'parts': [{'text': json.dumps(data, ensure_ascii=False)}]}}]}).encode()


DRAFT = {
    'summary': '남자가 공을 차고 관중이 환호합니다.',
    'headline': '이 슛, 진짜 들어갑니다',
    'post_caption': '마지막 1초 반전 #축구 #쇼츠',
    'captions': [{'start': 0.5, 'end': 2.0, 'text': '자, 간다!', 'original': "Here we go!"}],
    'narration': [{'start': 0.2, 'end': 1.8, 'text': '이 남자, 지금 각을 봅니다'},
                  {'start': 2.0, 'end': 3.6, 'text': '그런데 공이 휘어요'}],
    'uncertain': ['선수 이름은 확인되지 않음'],
}


class FakeEngine:
    """Writes a 44.1 kHz stereo sine of a fixed length so normalization is exercised."""
    name = 'fake'
    mock = False

    def __init__(self, seconds=1.0):
        self.seconds = seconds
        self.texts = []

    def synthesize(self, text, output_path):
        self.texts.append(text)
        rate = 44100
        frames = b''.join(struct.pack('<hh', v, v) for v in
                          (int(8000 * math.sin(i / 20)) for i in range(round(self.seconds * rate))))
        with wave.open(str(output_path), 'wb') as audio:
            audio.setparams((2, 2, rate, 0, 'NONE', 'not compressed'))
            audio.writeframes(frames)


class GeminiTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for module, name, value in ((app, 'DB', self.root / 'db.sqlite'),
                                    (production, 'PROJECT_ROOT', self.root / 'projects')):
            change = patch.object(module, name, value)
            change.start()
            self.addCleanup(change.stop)
        env = patch.dict('os.environ', {'GEMINI_API_KEY': 'test-key'})
        env.start()
        self.addCleanup(env.stop)
        app.init()
        gemini_ai.JOBS.clear()
        self.channel = production.create_channel({'name': '채널'})
        self.project = production.create_project({'title': 'CC 원본', 'channel_id': self.channel})
        production.update_project({'id': self.project, 'post_caption': '원본: 원작자 채널 (CC BY)'})

    def upload_source(self, seconds=12):
        source = self.root / 'source.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'color=blue:s=320x180:r=30:d={seconds}',
                        '-f', 'lavfi', '-i', f'sine=frequency=440:duration={seconds}', '-shortest',
                        '-c:v', 'libx264', '-c:a', 'aac', str(source)], check=True, capture_output=True, timeout=60)
        with source.open('rb') as stream:
            production.upload(self.project, stream, source.stat().st_size)

    # -- parsing ---------------------------------------------------------------

    def test_lines_are_clamped_sorted_and_not_overlapping(self):
        rows = gemini_ai.lines([
            {'start': 5, 'end': 9, 'text': '  둘째   줄 '},
            {'start': -1, 'end': 6, 'text': '첫 줄'},
            {'start': 8, 'end': 99, 'text': '끝'},
            {'start': 3, 'end': 4, 'text': ''},
            {'start': 'x', 'end': 4, 'text': '숫자 아님'},
            'nope',
        ], 10)
        self.assertEqual(rows, [{'start': 0, 'end': 5, 'text': '첫 줄'},
                                {'start': 5, 'end': 8, 'text': '둘째 줄'},
                                {'start': 8, 'end': 10, 'text': '끝'}])

    def test_short_flashes_are_held_until_readable(self):
        rows = gemini_ai.lines([{'start': 1, 'end': 1.2, 'text': '짧음'}, {'start': 1.5, 'end': 3, 'text': '다음'},
                                {'start': 5, 'end': 5.1, 'text': '홀로'}], 10)
        self.assertEqual([(r['start'], r['end']) for r in rows], [(1, 1.5), (1.5, 3), (5, 5.8)])

    def test_automate_dubs_speech_and_narrates_silence(self):
        applied = []
        result = {'draft': gemini_ai.draft_from(DRAFT, 4)}
        with patch.object(gemini_ai, 'analyze_now', return_value=result), \
             patch.object(gemini_ai, 'apply', side_effect=lambda *a, **k: applied.append(a[1])), \
             patch.object(gemini_ai, 'voice') as voice:
            gemini_ai.automate(self.project)
            self.assertEqual(applied, ['captions'])
            self.assertEqual(voice.call_args.args[2], 0)  # Korean dub: original audio muted
            result['draft']['captions'] = []
            gemini_ai.automate(self.project)
            self.assertEqual(applied, ['captions', 'narration'])
            self.assertEqual(voice.call_args.args[2], 0)  # JIN: no original sound by default

    def test_karaoke_fills_words_over_the_spoken_part(self):
        text = production.karaoke_text(production.cue_lines('자, 간다! 저걸 넣네'), 1.0, 3.25, '#ffffff')
        self.assertTrue(text.startswith('{\\1c&H004ae3ff&\\2c&H00ffffff&}'))
        self.assertEqual(sum(int(n) for n in __import__('re').findall(r'\\kf(\d+)', text)), 200)
        doc = {'headline': '제목', 'settings': {'karaoke': True}, 'cues': production.cues([{'text': '안녕 하세요', 'start': 0, 'end': 1.5}])}
        ass, srt = production.subtitles(doc, production.STYLES['basic'], 5, True)
        self.assertIn('\\kf', ass)
        self.assertIn('안녕 하세요', srt)
        doc['settings']['karaoke'] = False
        self.assertNotIn('\\kf', production.subtitles(doc, production.STYLES['basic'], 5, True)[0])
        self.assertIs(production.settings({'karaoke': True})['karaoke'], True)
        with self.assertRaises(ValueError):
            production.settings({'karaoke': 'yes'})

    def test_response_json_accepts_fenced_text_and_rejects_garbage(self):
        body = json.dumps({'candidates': [{'content': {'parts': [{'text': '```json\n{"a": 1}\n```'}]}}]})
        self.assertEqual(gemini_ai.response_json(body), {'a': 1})
        with self.assertRaisesRegex(ValueError, '형식'):
            gemini_ai.response_json(json.dumps({'candidates': [{'content': {'parts': [{'text': 'hello'}]}}]}))
        with self.assertRaisesRegex(ValueError, '읽지 못했'):
            gemini_ai.response_json(b'{}')
        with self.assertRaisesRegex(ValueError, '만들지 못했'):
            gemini_ai.draft_from({'captions': [], 'narration': []}, 10)

    def test_start_requires_key(self):
        with patch.dict('os.environ', {'GEMINI_API_KEY': '', 'GOOGLE_API_KEY': ''}):
            with self.assertRaisesRegex(ValueError, 'GEMINI_API_KEY'):
                gemini_ai.start(self.project)
            self.assertEqual(gemini_ai.default_engine(), 'mock')
        self.assertEqual(gemini_ai.default_engine(), 'gemini')

    # -- full editor flow with real FFmpeg ------------------------------------

    @unittest.skipUnless(FFMPEG, 'FFmpeg is required')
    def test_analyze_apply_voice_flow(self):
        self.upload_source()
        production.update_project({'id': self.project, 'clips': [{'start': 2, 'end': 4}, {'start': 7, 'end': 9}]})
        sent = {}

        def fake_post(url, payload, headers, label, **kwargs):
            sent.update(url=url, payload=payload, headers=headers)
            return gemini_body(DRAFT)

        with patch.object(narration, '_post', fake_post):
            gemini_ai.start(self.project, '친구처럼', worker=lambda run: run())
        state = gemini_ai.state(self.project)
        self.assertEqual(state['job']['status'], 'done', state['job'])
        self.assertTrue(sent['url'].endswith(gemini_ai.model() + ':generateContent'))
        self.assertEqual(sent['headers'], {'x-goog-api-key': 'test-key'})
        parts = sent['payload']['contents'][0]['parts']
        video = base64.b64decode(parts[0]['inline_data']['data'])
        self.assertEqual(parts[0]['inline_data']['mime_type'], 'video/mp4')
        self.assertLess(len(video), 2 * 1024 * 1024)
        self.assertIn('4.0초', parts[1]['text'])
        self.assertIn('친구처럼', parts[1]['text'])
        clip = self.root / 'sent.mp4'
        clip.write_bytes(video)
        length = float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                                '-of', 'csv=p=0', str(clip)]))
        self.assertAlmostEqual(length, 4.0, delta=0.2)
        draft = state['result']['draft']
        self.assertEqual(draft['narration'][1]['text'], '그런데 공이 휘어요')
        self.assertEqual(draft['captions'][0]['original'], 'Here we go!')

        gemini_ai.apply(self.project, 'captions', draft['captions'], show_original=True)
        cue = production.project(self.project)['document']['cues'][0]
        self.assertEqual((cue['text'], cue['sub']), ('자, 간다!', 'Here we go!'))
        applied = gemini_ai.apply(self.project, 'narration', draft['narration'], draft['headline'], draft['post_caption'])
        self.assertEqual(applied['cues'], 2)
        doc = production.project(self.project)['document']
        self.assertEqual([c['text'] for c in doc['cues']], ['이 남자, 지금 각을 봅니다', '그런데 공이 휘어요'])
        self.assertEqual(doc['headline'], '이 슛, 진짜 들어갑니다')
        self.assertTrue(doc['post_caption'].startswith('마지막 1초 반전'))
        self.assertIn('원작자 채널 (CC BY)', doc['post_caption'])
        self.assertIsNone(doc['approved_hash'])

        engine = FakeEngine(1.0)
        with patch.object(narration, 'configured_engine', return_value=engine):
            gemini_ai.start_voice(self.project, 'gemini', 30, worker=lambda run: run())
        job = gemini_ai.state(self.project)['job']
        self.assertEqual(job['status'], 'done', job)
        self.assertEqual(engine.texts, ['이 남자, 지금 각을 봅니다', '그런데 공이 휘어요'])
        doc = production.project(self.project)['document']
        voice = doc['gemini']['voice']
        self.assertEqual([line['start'] for line in voice['lines']], [0.2, 2.0])
        self.assertEqual(doc['audio_mix']['source_volume'], 30)
        clip = doc['audio_mix']['narration']['clip']
        self.assertAlmostEqual(clip['duration'], 3.0, delta=0.05)
        self.assertEqual([c['start'] for c in doc['cues']], [0.2, 2.0])
        self.assertLessEqual(doc['cues'][0]['end'], 2.0)
        with wave.open(str(production.audio_directory(production.project(self.project)) / (clip['id'] + '.audio')), 'rb') as audio:
            self.assertEqual((audio.getnchannels(), audio.getframerate()), (1, gemini_ai.RATE))
            pcm = audio.readframes(audio.getnframes())
        self.assertEqual(max(pcm[:round(0.15 * gemini_ai.RATE) * 2]), 0)  # silent before the first line
        self.assertGreater(max(pcm[round(0.5 * gemini_ai.RATE) * 2:round(0.6 * gemini_ai.RATE) * 2]), 0)

        if Path(production.FONT).is_file():
            production.approve(self.project)
            production.start_render(self.project)
            self.assertTrue(production.process_next_render())
            self.assertEqual(production.project(self.project)['status'], 'completed')
            output = production.asset(self.project, 'output')
            probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries',
                                                        'stream=codec_type,width,height:format=duration',
                                                        '-of', 'json', str(output)]))
            self.assertAlmostEqual(float(probe['format']['duration']), 4.0, delta=0.2)
            self.assertIn('audio', [s['codec_type'] for s in probe['streams']])

    @unittest.skipUnless(FFMPEG and Path(production.FONT).is_file(), 'FFmpeg and the font are required')
    def test_korean_dub_mutes_original_and_renders_voice(self):
        self.upload_source()
        production.update_project({'id': self.project, 'clips': [{'start': 1, 'end': 5}]})
        gemini_ai.apply(self.project, 'captions', [{'start': 0.5, 'end': 2.0, 'text': '자, 간다!', 'original': 'Here we go!'}])
        with patch.object(narration, 'configured_engine', return_value=FakeEngine(1.0)):
            gemini_ai.voice(self.project, 'gemini', 0)
        doc = production.project(self.project)['document']
        self.assertEqual(doc['audio_mix']['source_volume'], 0)
        clip_id = doc['audio_mix']['narration']['clip']['id']
        self.assertEqual(production.asset(self.project, 'clip:' + clip_id).suffix, '.audio')  # live timeline playback
        with self.assertRaises(ValueError):
            production.asset(self.project, 'clip:../../x')
        production.approve(self.project)
        production.start_render(self.project)
        self.assertTrue(production.process_next_render())
        output = production.asset(self.project, 'output')
        def peak(start, length):
            raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-ss', str(start), '-t', str(length), '-i', str(output),
                                           '-ac', '1', '-f', 's16le', '-'])
            return max(abs(v) for v in struct.unpack(f'<{len(raw)//2}h', raw)) if raw else 0
        self.assertEqual(peak(2.8, 1.0), 0)  # 440 Hz original is gone outside the Korean line
        self.assertGreater(peak(0.8, 0.5), 1000)  # Korean voice line is there

    @unittest.skipUnless(FFMPEG, 'FFmpeg is required')
    def test_voice_speeds_up_slightly_or_explains_overflow(self):
        self.upload_source()
        production.update_project({'id': self.project, 'clips': [{'start': 0, 'end': 4}]})
        rows = [{'start': 0, 'end': 2, 'text': '첫 줄'}, {'start': 2, 'end': 4, 'text': '둘째 줄'}]
        gemini_ai.apply(self.project, 'narration', rows)
        with patch.object(narration, 'configured_engine', return_value=FakeEngine(2.3)):
            result = gemini_ai.voice(self.project, 'gemini')
        self.assertGreater(result['voice']['tempo'], 1)
        self.assertLessEqual(result['voice']['lines'][-1]['end'], 4.05)
        with patch.object(narration, 'configured_engine', return_value=FakeEngine(4.0)):
            with self.assertRaisesRegex(ValueError, '가장 긴 줄'):
                gemini_ai.voice(self.project, 'gemini')

    def test_apply_needs_lines_and_kind(self):
        p = production.project(self.project)
        p['document']['source'] = {'filename': 'x.source', 'duration': 30.0, 'width': 1920, 'height': 1080, 'audio': True}
        production.store(p)
        with self.assertRaisesRegex(ValueError, '종류'):
            gemini_ai.apply(self.project, 'other', DRAFT['narration'])
        with self.assertRaisesRegex(ValueError, '없습니다'):
            gemini_ai.apply(self.project, 'captions', [{'start': 1, 'end': 2, 'text': ' '}])
        with self.assertRaisesRegex(ValueError, '비어 있습니다'):
            gemini_ai.voice(self.project, 'mock')

    # -- TTS engines ---------------------------------------------------------

    def test_gemini_tts_wraps_raw_pcm_and_keeps_wav(self):
        pcm = struct.pack('<4h', 0, 1000, -1000, 0) * 100
        target = self.root / 'raw.wav'
        body = {'candidates': [{'content': {'parts': [{'inlineData': {
            'mimeType': 'audio/L16;codec=pcm;rate=24000', 'data': base64.b64encode(pcm).decode()}}]}}]}
        with patch.object(narration, '_post', return_value=json.dumps(body).encode()) as post:
            engine = narration.configured_engine('gemini')
            engine.synthesize('안녕하세요', target)
        url, payload, headers, _ = post.call_args.args
        self.assertIn('-tts:generateContent', url)
        self.assertEqual(payload['generationConfig']['responseModalities'], ['AUDIO'])
        self.assertEqual(payload['generationConfig']['speechConfig']['voiceConfig']['prebuiltVoiceConfig']['voiceName'], 'Kore')
        with wave.open(str(target), 'rb') as audio:
            self.assertEqual((audio.getframerate(), audio.getnframes()), (24000, 400))
        riff = target.read_bytes()
        body['candidates'][0]['content']['parts'][0]['inlineData'] = {'mimeType': 'audio/wav', 'data': base64.b64encode(riff).decode()}
        copy = self.root / 'copy.wav'
        with patch.object(narration, '_post', return_value=json.dumps(body).encode()):
            engine.synthesize('다시', copy)
        self.assertEqual(copy.read_bytes(), riff)

    def test_fish_audio_sends_voice_and_model(self):
        with patch.dict('os.environ', {'FISH_AUDIO_API_KEY': 'fish', 'FISH_AUDIO_VOICE_ID': 'v1', 'FISH_AUDIO_MODEL': 's1'}):
            engine = narration.configured_engine('fishaudio')
        with patch.object(narration, '_post', return_value=b'RIFF....') as post:
            engine.synthesize('안녕', self.root / 'f.wav')
        url, payload, headers, _ = post.call_args.args
        self.assertEqual(url, 'https://api.fish.audio/v1/tts')
        self.assertEqual(payload, {'text': '안녕', 'format': 'wav', 'reference_id': 'v1'})
        self.assertEqual(headers, {'Authorization': 'Bearer fish', 'model': 's1'})
        with patch.dict('os.environ', {'FISH_AUDIO_API_KEY': ''}):
            with self.assertRaisesRegex(ValueError, 'FISH_AUDIO_API_KEY'):
                narration.configured_engine('fishaudio')

    # -- CC automation ---------------------------------------------------------

    def test_cc_auto_short_runs_gemini_before_approval(self):
        p = production.project(self.project)
        p['document']['source'] = {'filename': 'x.source', 'duration': 245.0, 'width': 1920, 'height': 1080, 'audio': True}
        p['document']['share_import'] = {'status': 'imported'}
        production.store(p)
        with production.CONNECT() as con:
            con.execute('INSERT INTO cc_jobs VALUES (?,?,?,?,?,?,?)',
                        (self.project, 'AAAAAAAAAA1', 'auto', 'running', '', production.now(), production.now()))
        calls = []

        def automate(project_id):
            calls.append(production.project(project_id)['document']['clips'])
            production.update_project({'id': project_id, 'cues': [{'text': '해설', 'start': 0, 'end': 2}]})

        with patch('highlights.suggest', return_value={'candidates': [{'start': 40.0, 'duration': 22.0}]}), \
             patch.object(production, 'start_render', return_value={'status': 'queued'}):
            cc_library.auto_short(self.project, wait=lambda _: {'status': 'imported'}, ai=True, automate=automate)
        self.assertEqual(calls, [[{'start': 40.0, 'end': 62.0}]])
        p = production.project(self.project)
        self.assertEqual(p['status'], 'approved')
        self.assertEqual(p['document']['cues'][0]['text'], '해설')

        def broken(project_id):
            raise ValueError('Gemini 요청이 거절됐습니다.')

        with patch('highlights.suggest', return_value={'candidates': [{'start': 40.0, 'duration': 22.0}]}), \
             patch.object(production, 'start_render') as render:
            cc_library.auto_short(self.project, wait=lambda _: {'status': 'imported'}, ai=True, automate=broken)
        render.assert_not_called()
        with production.CONNECT() as con:
            status, message = con.execute('SELECT status,message FROM cc_jobs WHERE project_id=?', (self.project,)).fetchone()
        self.assertEqual(status, 'error')
        self.assertIn('거절', message)


if __name__ == '__main__':
    unittest.main()
