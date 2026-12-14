import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import gemini_ai
import music_library
import production

FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


class MoodTests(unittest.TestCase):
    def test_mood_is_cleaned_and_asked_for(self):
        base = {'captions': [{'start': 0, 'end': 1, 'text': '가'}], 'narration': []}
        self.assertEqual(gemini_ai.draft_from({**base, 'mood': '긴장'}, 5)['mood'], '긴장')
        self.assertEqual(gemini_ai.draft_from({**base, 'mood': 'rock'}, 5)['mood'], '잔잔')
        self.assertIn('mood', gemini_ai.SCHEMA['required'])
        self.assertNotIn('music', gemini_ai.SCHEMA['properties'])


@unittest.skipUnless(FFMPEG, 'FFmpeg is required')
class MusicLibraryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for module, name, value in ((app, 'DB', self.root / 'db.sqlite'),
                                    (production, 'PROJECT_ROOT', self.root / 'projects')):
            change = patch.object(module, name, value)
            change.start()
            self.addCleanup(change.stop)
        env = patch.dict('os.environ', {'MFLOW_MUSIC_DIR': str(self.root / 'music'),
                                        'MFLOW_DOWNLOADS_DIR': str(self.root / 'Downloads')})
        env.start()
        self.addCleanup(env.stop)
        app.init()
        channel = production.create_channel({'name': '채널'})
        self.project = production.create_project({'title': '음악', 'channel_id': channel})
        production.update_project({'id': self.project, 'post_caption': '원본: 작가 (CC BY)'})
        source = self.root / 'source.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=320x180:r=30:d=6', '-f', 'lavfi',
                        '-i', 'sine=frequency=440:duration=6', '-shortest', '-c:v', 'libx264', '-c:a', 'aac', str(source)],
                       check=True, capture_output=True, timeout=60)
        with source.open('rb') as stream:
            production.upload(self.project, stream, source.stat().st_size)

    def track(self, relative, seconds=20, note=None):
        path = self.root / 'music' / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'sine=frequency=880:duration={seconds}',
                        '-c:a', 'libmp3lame', str(path)], check=True, capture_output=True, timeout=60)
        if note:
            path.with_suffix('.txt').write_text(note, encoding='utf-8')
        return path

    def test_tracks_are_grouped_by_mood_folder(self):
        self.track('긴장/Chase.mp3', note='Chase by Someone (YouTube Audio Library)')
        self.track('loose.mp3')
        (self.root / 'music' / 'README.md').write_text('x', encoding='utf-8')
        found = {t['name']: t for t in music_library.state()['tracks']}
        self.assertEqual(set(found), {'Chase', 'loose'})
        self.assertEqual((found['Chase']['mood'], found['loose']['mood']), ('긴장', '기타'))
        self.assertEqual(found['Chase']['attribution'], 'Chase by Someone (YouTube Audio Library)')
        self.assertAlmostEqual(found['Chase']['duration'], 20, delta=0.2)

    def download(self, name, age_days=0):
        path = self.root / 'Downloads' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=frequency=660:duration=8',
                        '-c:a', 'libmp3lame', str(path)], check=True, capture_output=True, timeout=60)
        if age_days:
            old = path.stat().st_mtime - age_days * 86400
            os.utime(path, (old, old))
        return path

    def test_recent_downloads_are_offered_and_imported_into_a_mood_folder(self):
        self.download('Slow Burn - Zenith Bikini.mp3')
        self.download('Old Song.mp3', age_days=10)
        (self.root / 'Downloads' / 'notes.txt').write_text('x', encoding='utf-8')
        (self.root / 'Downloads' / 'half.mp3.crdownload').write_bytes(b'x')
        offered = music_library.state()['downloads']
        self.assertEqual([d['file'] for d in offered], ['Slow Burn - Zenith Bikini.mp3'])
        track = music_library.import_download('Slow Burn - Zenith Bikini.mp3', '긴장', 'Slow Burn by Zenith Bikini')
        self.assertEqual((track['mood'], track['attribution']), ('긴장', 'Slow Burn by Zenith Bikini'))
        self.assertTrue((self.root / 'music' / '긴장' / 'Slow Burn - Zenith Bikini.mp3').is_file())
        self.assertFalse((self.root / 'Downloads' / 'Slow Burn - Zenith Bikini.mp3').exists())
        self.assertEqual(music_library.state()['downloads'], [])
        self.download('Slow Burn - Zenith Bikini.mp3')  # same name again: kept apart, not overwritten
        again = music_library.import_download('Slow Burn - Zenith Bikini.mp3', '긴장')
        self.assertEqual((again['name'], again['mood']), ('Slow Burn - Zenith Bikini (2)', '긴장'))
        self.download('Other.mp3')
        self.assertEqual(music_library.import_download('Other.mp3', 'unknown')['mood'], '기타')

    def test_import_refuses_paths_outside_downloads(self):
        self.download('a.mp3')
        for name in ('../music/a.mp3', '..\\a.mp3', 'missing.mp3', 'notes.txt'):
            with self.assertRaises(ValueError):
                music_library.import_download(name, '긴장')

    def test_use_puts_the_track_under_the_voice_and_credits_it(self):
        self.track('웃김/Bounce.mp3', note='Bounce - Artist')
        track = music_library.tracks()[0]
        result = music_library.use(self.project, track['id'])
        self.assertIn('Bounce', result['message'])
        doc = production.project(self.project)['document']
        music = doc['audio_mix']['music']
        self.assertEqual((music['volume'], music['clip']['name']), (30, '배경음악: Bounce'))
        self.assertTrue(doc['audio_mix']['duck']['enabled'])
        self.assertTrue(doc['post_caption'].endswith('배경음악: Bounce - Artist'))
        music_library.use(self.project, track['id'])  # twice: credit is not repeated
        self.assertEqual(production.project(self.project)['document']['post_caption'].count('Bounce - Artist'), 1)
        production.update_project({'id': self.project, 'clips': [{'start': 0, 'end': 5}]})
        production.approve(self.project)
        production.start_render(self.project)
        self.assertTrue(production.process_next_render())
        music_library.remove(self.project)
        self.assertNotIn('clip', production.project(self.project)['document']['audio_mix']['music'])
        with self.assertRaisesRegex(ValueError, '찾을 수 없'):
            music_library.use(self.project, 'nope')

    def test_auto_prefers_the_mood_and_handles_an_empty_folder(self):
        self.assertIsNone(music_library.auto(self.project, '긴장'))
        self.track('감동/Slow.mp3')
        self.track('긴장/Fast.mp3')
        self.assertEqual(music_library.auto(self.project, '긴장')['track'], 'Fast')
        self.assertEqual(music_library.auto(self.project, '신남')['track'] in ('Slow', 'Fast'), True)

    def test_automate_drops_all_original_sound_and_adds_music(self):
        draft = {'summary': '', 'headline': '제목', 'post_caption': '', 'uncertain': [], 'duration': 6,
                 'captions': [{'start': 0.5, 'end': 2, 'text': '안녕'}], 'narration': [], 'mood': '긴장'}
        calls = []
        with patch.object(gemini_ai, 'analyze_now', return_value={'draft': draft}), \
             patch.object(gemini_ai, 'apply'), \
             patch.object(gemini_ai, 'voice', side_effect=lambda *a, **k: calls.append((a, k))), \
             patch.object(music_library, 'auto', side_effect=lambda p, mood: calls.append(('music', mood))):
            gemini_ai.automate(self.project)
        self.assertEqual(calls[0][0][2], 0)
        self.assertIs(calls[0][1]['background'], True)  # source effects only, when installed
        self.assertEqual(calls[1], ('music', '긴장'))

if __name__ == '__main__':
    unittest.main()
