import json
import math
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import app
import gemini_ai
import narration
import production
import separate

FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))
# Left = voice (440 Hz, also on the right: centred) + street (1000 Hz); right = voice - street.
STEREO = ('aevalsrc=0.3*sin(2*PI*440*t)+0.3*sin(2*PI*1000*t)|'
          '0.3*sin(2*PI*440*t)-0.3*sin(2*PI*1000*t):s=44100:d={d}')


class FakeEngine:
    name = 'fake'
    mock = False

    def synthesize(self, text, output_path):
        rate = 24000
        frames = b''.join(struct.pack('<h', int(8000 * math.sin(2 * math.pi * 300 * i / rate)))
                          for i in range(rate))
        with wave.open(str(output_path), 'wb') as audio:
            audio.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
            audio.writeframes(frames)


def band(path, frequency, start=0, length=1.0):
    """Peak level of one frequency band in a stretch of audio, as a mono phone speaker plays it."""
    raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-ss', str(start), '-t', str(length), '-i', str(path),
                                   '-af', f'pan=mono|c0=c0+c1,bandpass=f={frequency}:width_type=q:w=8,bandpass=f={frequency}:width_type=q:w=8',
                                   '-f', 's16le', '-'])
    values = struct.unpack(f'<{len(raw) // 2}h', raw)
    return max(abs(v) for v in values[len(values) // 5:]) if values else 0


@unittest.skipUnless(FFMPEG, 'FFmpeg is required')
class SeparateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for module, name, value in ((app, 'DB', self.root / 'db.sqlite'),
                                    (production, 'PROJECT_ROOT', self.root / 'projects'),
                                    (separate, 'POINTER', self.root / 'none.txt'),
                                    (separate, 'SFX_POINTER', self.root / 'none.json')):
            change = patch.object(module, name, value)
            change.start()
            self.addCleanup(change.stop)
        env = patch.dict('os.environ', {'MFLOW_DEMUCS_PYTHON': ''})
        env.start()
        self.addCleanup(env.stop)
        app.init()
        separate.JOBS.clear()
        channel = production.create_channel({'name': '채널'})
        self.project = production.create_project({'title': '더빙', 'channel_id': channel})

    def upload(self, audio, seconds=8):
        source = self.root / 'source.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'color=blue:s=320x180:r=30:d={seconds}',
                        '-f', 'lavfi', '-i', audio.format(d=seconds), '-shortest',
                        '-c:v', 'libx264', '-c:a', 'aac', '-b:a', '192k', str(source)],
                       check=True, capture_output=True, timeout=60)
        with source.open('rb') as stream:
            production.upload(self.project, stream, source.stat().st_size)

    def test_simple_engine_keeps_the_sides_and_drops_the_centre(self):
        self.upload(STEREO)
        self.assertEqual(separate.engine(), 'simple')
        data = separate.separate_now(self.project)
        self.assertEqual(data['engine'], 'simple')
        p = production.project(self.project)
        stem = separate.stem_path(p)
        self.assertEqual(production.asset(self.project, 'background'), stem)
        self.assertGreater(band(stem, 1000, 2), 5000)
        self.assertLess(band(stem, 440, 2), band(stem, 1000, 2) / 8)
        # A new source makes the old stem stale.
        p['document']['source']['filename'] = 'other.source'
        production.store(p)
        self.assertIsNone(separate.stem_path(production.project(self.project)))

    def test_slow_probe_falls_back_and_no_temp_file_is_left(self):
        self.upload(STEREO)
        slow = subprocess.TimeoutExpired(['ffprobe'], 30)
        with patch.object(separate, 'probe_channels', side_effect=slow):
            self.assertEqual(separate.separate_now(self.project)['engine'], 'simple')
        stem = separate.stem_path(production.project(self.project))
        self.assertEqual(sorted(p.name for p in stem.parent.glob('background*')), ['background.json', 'background.wav'])

    def test_mono_source_needs_the_ai_engine(self):
        self.upload('sine=frequency=440:duration={d}')
        with self.assertRaisesRegex(ValueError, '모노'):
            separate.separate_now(self.project)
        self.assertIsNone(separate.keep_background(self.project))

    @unittest.skipIf(os.name == 'nt', 'fake demucs is a shell script')
    def test_demucs_engine_runs_the_configured_python(self):
        self.upload(STEREO)
        fake = self.root / 'python'
        fake.write_text(f'''#!{sys.executable}
import shutil, sys
from pathlib import Path
args = sys.argv[1:]
assert args[:4] == ['-m', 'demucs.separate', '--two-stems', 'vocals'], args
out = Path(args[args.index('-o') + 1]) / 'htdemucs'
out.mkdir(parents=True)
shutil.copy(args[-1], out / 'no_vocals.wav')
''')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        with patch.dict('os.environ', {'MFLOW_DEMUCS_PYTHON': str(fake)}):
            self.assertEqual(separate.engine(), 'demucs')
            self.assertTrue(separate.state(self.project)['ai'])
            self.assertEqual(separate.separate_now(self.project)['engine'], 'demucs')
        stem = separate.stem_path(production.project(self.project))
        self.assertGreater(band(stem, 440, 2), 3000)  # fake keeps everything: proves the file came through

    def fake_effects(self):
        """A stand-in for scripts/sfx_separate.py: 'effects' = the side signal (the 1000 Hz street)."""
        fake = self.root / 'sfx_python'
        fake.write_text(f'''#!{sys.executable}
import subprocess, sys
args = sys.argv[1:]
assert args[0].endswith('sfx_separate.py') and '--checkpoint' in args, args
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', args[-2], '-af',
                'pan=stereo|c0=0.7*c0-0.7*c1|c1=0.7*c0-0.7*c1', args[-1]], check=True)
''')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        (self.root / 'model.chpt').write_bytes(b'x')
        (self.root / 'cfg.yaml').write_text('x')
        pointer = self.root / 'sfx.json'
        pointer.write_text(json.dumps({'python': str(fake), 'msst': str(self.root), 'checkpoint': str(self.root / 'model.chpt'),
                                       'config': str(self.root / 'cfg.yaml')}))
        change = patch.object(separate, 'SFX_POINTER', pointer)
        change.start()
        self.addCleanup(change.stop)

    def test_dub_without_effects_separator_has_no_original_sound(self):
        self.upload(STEREO)
        gemini_ai.apply(self.project, 'captions', [{'start': 0.5, 'end': 1.5, 'text': '자, 간다!'}])
        with patch.object(narration, 'configured_engine', return_value=FakeEngine()):
            result = gemini_ai.voice(self.project, 'gemini', 0, background=True)
        self.assertIn('효과음 분리가 설치되지 않아', result['message'])
        self.assertNotIn('background_volume', production.project(self.project)['document']['audio_mix'])

    @unittest.skipIf(os.name == 'nt', 'fake separator is a shell script')
    def test_dub_keeps_background_under_korean_voice(self):
        self.fake_effects()
        self.assertEqual(separate.engine(), 'effects')
        self.upload(STEREO)
        production.update_project({'id': self.project, 'clips': [{'start': 1, 'end': 5}]})
        gemini_ai.apply(self.project, 'captions', [{'start': 0.5, 'end': 1.5, 'text': '자, 간다!'}])
        with patch.object(narration, 'configured_engine', return_value=FakeEngine()):
            result = gemini_ai.voice(self.project, 'gemini', 0, background=True)
        self.assertIn('원본 효과음은 남겼어요', result['message'])
        self.assertEqual(separate.info(production.project(self.project))['engine'], 'effects')
        mix = production.project(self.project)['document']['audio_mix']
        self.assertEqual((mix['source_volume'], mix['background_volume']), (0, 100))
        production.approve(self.project)
        production.start_render(self.project)
        self.assertTrue(production.process_next_render())
        output = production.asset(self.project, 'output')
        self.assertGreater(band(output, 1000, 2.5), 2000)  # street sound stays
        self.assertLess(band(output, 440, 2.5), 600)  # original voice is gone
        self.assertGreater(band(output, 300, 0.6, 0.8), 2000)  # Korean voice
        separate.use(self.project, 0)
        self.assertNotIn('background_volume', production.project(self.project)['document']['audio_mix'])
        p = production.project(self.project)
        p['document']['source']['filename'] = 'other.source'  # new source: the old stem no longer fits
        production.store(p)
        with self.assertRaisesRegex(ValueError, '먼저'):
            separate.use(self.project, 50)

    def test_start_runs_in_a_worker_and_reports(self):
        self.upload(STEREO)
        jobs = []
        state = separate.start(self.project, volume=80, worker=jobs.append)
        self.assertEqual(state['job']['status'], 'running')
        with self.assertRaisesRegex(ValueError, '이미'):
            separate.start(self.project, worker=jobs.append)
        jobs[0]()
        state = separate.state(self.project)
        self.assertEqual(state['job']['status'], 'done')
        self.assertEqual(state['background_volume'], 80)
        self.assertEqual(state['ready']['engine'], 'simple')


if __name__ == '__main__':
    unittest.main()


class ErrorLineTests(unittest.TestCase):
    def test_picks_exception_line_not_caret(self):
        stderr = (b'Traceback (most recent call last):\n  File "x.py", line 1\n'
                  b'yaml.constructor.ConstructorError: could not determine a constructor\n'
                  b'  in "<unicode string>", line 65, column 16:\n      mixup_probs: !!python/tuple\n'
                  b'                   ^\n')
        self.assertTrue(separate.error_line(stderr).startswith('yaml.constructor.ConstructorError'))

    def test_falls_back_to_last_meaningful_line(self):
        self.assertEqual(separate.error_line(b'first\n  second line\n   ^^^\n'), 'second line')
        self.assertEqual(separate.error_line(b''), '')
