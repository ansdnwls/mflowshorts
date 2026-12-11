"""English captions, key-less highlight candidates and the upload sheet."""
import csv
import io
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import app
import highlights
import production


def words(lines):
    return [' '.join(w for w, _ in line) for line in lines]


class CaptionWrapTests(unittest.TestCase):
    def test_english_call_to_action_is_not_cut(self):
        lines = words(production.cue_lines('Try Marathon for free December 8-15'))
        self.assertEqual(' '.join(lines), 'Try Marathon for free December 8-15')
        self.assertEqual(lines, ['Try Marathon for free', 'December 8-15'])

    def test_short_english_line_stays_on_one_line(self):
        self.assertEqual(words(production.cue_lines('3 runners. 1 exit.')), ['3 runners. 1 exit.'])

    def test_korean_wrapping_is_unchanged(self):
        text = '직접 작성한 자막이 길어지면 줄이 바뀝니다'
        self.assertEqual(words(production.cue_lines(text)), ['직접 작성한 자막이', '길어지면 줄이 바뀝니다'])

    def test_long_cue_keeps_every_word(self):
        text = '하나 둘 셋 넷 다섯 여섯 일곱 여덟 아홉 열 열하나 열둘 열셋 열넷 열다섯 열여섯'
        self.assertEqual(' '.join(words(production.cue_lines(text))), text)
        self.assertGreater(len(production.cue_lines(text)), 3)

    def test_long_english_word_is_split_by_width(self):
        word = 'Supercalifragilisticexpialidocious'
        pieces = [w for w, _ in production.caption_words(word)]
        self.assertEqual(''.join(pieces), word)
        self.assertTrue(all(production.text_units(p) <= production.CAPTION_LINE_CHARS for p in pieces))


class HighlightWindowTests(unittest.TestCase):
    def test_best_window_covers_the_burst(self):
        scores = [0.1] * 60
        for t in range(30, 40):
            scores[t] = 1.0
        best = highlights.windows(scores, 22, count=3)
        self.assertLessEqual(best[0]['start'], 30)
        self.assertGreaterEqual(best[0]['start'] + 22, 40)
        starts = [w['start'] for w in best]
        self.assertEqual(len(starts), len(set(starts)))
        for a in starts:
            for b in starts:
                if a != b:
                    self.assertGreaterEqual(abs(a - b), 22 * 0.75)

    def test_short_source_is_one_candidate(self):
        self.assertEqual(highlights.windows([0.5] * 10, 22), [{'start': 0, 'duration': 10, 'score': 0.5, 'peak': 0}])

    def test_silent_source_uses_motion_only(self):
        rows = [{'t': i, 'motion': float(i), 'audio': highlights.SILENCE_DB} for i in range(30)]
        scores = highlights.score(rows)
        self.assertEqual(scores[-1], 1.0)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe') and Path(production.FONT).is_file(),
                     'needs FFmpeg and a caption font')
class CampaignRenderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = patch.object(app, 'DB', Path(self.temp.name) / 'db.sqlite'); self.db.start()
        self.root = patch.object(production, 'PROJECT_ROOT', Path(self.temp.name) / 'projects'); self.root.start()
        app.init()
        channel = production.create_channel({'name': 'EN channel'})
        self.ident = production.create_project({'title': 'Clutch extraction', 'channel_id': channel})
        # 40 s: calm, then 10 s of motion + loud noise from 20 s, then calm again.
        self.source = Path(self.temp.name) / 'source.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=0x223344:s=320x180:r=15:d=20',
            '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=15:d=10',
            '-f', 'lavfi', '-i', 'color=c=0x334422:s=320x180:r=15:d=10',
            '-f', 'lavfi', '-i', 'sine=f=220:sample_rate=16000:d=20',
            '-f', 'lavfi', '-i', 'anoisesrc=a=0.6:sample_rate=16000:d=10',
            '-f', 'lavfi', '-i', 'sine=f=330:sample_rate=16000:d=10',
            '-filter_complex', '[3:a]volume=0.03[a0];[5:a]volume=0.03[a2];'
                               '[0:v][a0][1:v][4:a][2:v][a2]concat=n=3:v=1:a=1[v][a]',
            '-map', '[v]', '-map', '[a]', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', str(self.source)], check=True, capture_output=True)
        with self.source.open('rb') as reader:
            production.upload(self.ident, reader, self.source.stat().st_size)

    def tearDown(self):
        self.root.stop(); self.db.stop(); self.temp.cleanup()

    def test_highlight_candidates_find_the_action(self):
        result = highlights.suggest(self.ident, 18)
        first = result['candidates'][0]
        self.assertEqual(result['method'], 'motion+audio')
        self.assertLessEqual(first['start'], 20)
        self.assertGreaterEqual(first['start'] + first['duration'], 30)
        self.assertEqual(highlights.suggest(self.ident, 18), result)  # cached
        with self.assertRaises(ValueError):
            highlights.suggest(self.ident, 40)

    def test_upload_sheet_is_in_the_archive(self):
        caption = 'Clutch exit. Try Marathon for free December 8-15 #BungiePartner #Marathon'
        cfg = {**production.default_settings(), 'start': 18, 'duration': 20, 'layout': 'fill'}
        production.update_project({'id': self.ident, 'headline': 'This extraction was INSANE',
                                   'post_caption': caption, 'credit': 'Footage: Bungie',
                                   'cues': [{'text': 'Try Marathon for free December 8-15', 'start': 15, 'end': 20}],
                                   'settings': cfg})
        production.approve(self.ident)
        production.update_project({'id': self.ident, 'post_caption': caption + ' '})  # unchanged after strip
        self.assertIsNotNone(production.project(self.ident)['document']['approved_hash'])
        production.update_project({'id': self.ident, 'post_caption': caption + ' #Shorts'})
        self.assertIsNone(production.project(self.ident)['document']['approved_hash'])
        production.approve(self.ident)
        with patch.object(production, 'state', return_value={'render_available': True}):
            production.start_render(self.ident)
        self.assertTrue(production.process_next_render())
        self.assertEqual(production.project(self.ident)['status'], 'completed')
        with zipfile.ZipFile(production.asset(self.ident, 'archive')) as archive:
            self.assertIn('upload-sheet.csv', archive.namelist())
            text = archive.read('upload-sheet.csv').decode('utf-8-sig')
        row = next(csv.DictReader(io.StringIO(text)))
        self.assertEqual(row['title'], 'Clutch extraction')
        self.assertEqual(row['on_screen_title'], 'This extraction was INSANE')
        self.assertEqual(row['hashtags'], '#BungiePartner #Marathon #Shorts')
        self.assertEqual(row['source_segments'], '0:18.0-0:38.0')
        self.assertEqual(row['on_screen_text'], '0:15.0-0:20.0 Try Marathon for free December 8-15')
        self.assertEqual(row['duration_s'], '20.0')
        self.assertEqual(row['audio'], 'original audio only')
        self.assertEqual(row['credit'], 'Footage: Bungie')


if __name__ == '__main__':
    unittest.main()
