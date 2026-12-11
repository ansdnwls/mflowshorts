import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import combo
import production

FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


class PlanTests(unittest.TestCase):
    def test_round_robin_takes_the_best_of_each_video_first(self):
        a = [{'start': 30}, {'start': 5}, {'start': 60}]
        b = [{'start': 12}]
        picks = combo.plan([a, b])
        self.assertEqual([(i, c['start']) for i, c in picks], [(0, 5), (0, 30), (1, 12)])
        five = [[{'start': i}] for i in range(5)]
        self.assertEqual([i for i, _ in combo.plan(five)], [0, 1, 2])
        self.assertEqual(combo.plan([[{'start': 1}]]), [(0, {'start': 1})])

    def test_credit_names_every_author_once(self):
        self.assertEqual(combo.credit(['A', 'B', 'A']), '출처. A · B (CC BY)')
        self.assertLessEqual(len(combo.credit(['x' * 40, 'y' * 40])), 60)


class StartTests(unittest.TestCase):
    def test_bad_requests_are_refused(self):
        for data, text in (({'video_ids': []}, '1~5'), ({'video_ids': ['a'] * 2}, '1~5'),
                           ({'video_ids': list('abcdef')}, '1~5'),
                           ({'video_ids': ['a'], 'mode': 'x'}, '방식'),
                           ({'video_ids': ['a'], 'piece': 30}, '4~15')):
            with self.assertRaisesRegex(ValueError, text):
                combo.start(data, None, None, None, spawn=False)


@unittest.skipUnless(FFMPEG, 'FFmpeg is required')
class RunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for module, name, value in ((app, 'DB', self.root / 'db.sqlite'),
                                    (production, 'PROJECT_ROOT', self.root / 'projects')):
            change = patch.object(module, name, value)
            change.start()
            self.addCleanup(change.stop)
        app.init()
        combo.JOBS.clear()
        self.channel = production.create_channel({'name': '채널'})

    def source(self, name, size, seconds, audio):
        path = self.root / f'{name}.mp4'
        args = ['-f', 'lavfi', '-i', f'testsrc=s={size}:r=25:d={seconds}']
        if audio:
            args += ['-f', 'lavfi', '-i', f'sine=frequency=500:duration={seconds}', '-shortest', '-c:a', 'aac']
        subprocess.run(['ffmpeg', '-v', 'error', *args, '-c:v', 'libx264', str(path)], check=True, capture_output=True, timeout=60)
        project = production.create_project({'title': name, 'channel_id': self.channel})
        with path.open('rb') as stream:
            production.upload(project, stream, path.stat().st_size)
        return project

    def test_two_videos_become_one_short_with_three_cuts(self):
        first = self.source('wide', '640x360', 30, True)
        second = self.source('tall', '360x640', 20, False)  # vertical and silent: padded, silence added
        videos = [{'id': 'aaaaaaaaaaa', 'title': '첫 영상', 'channel': '작가A'},
                  {'id': 'bbbbbbbbbbb', 'title': '둘째 영상', 'channel': '작가B'}]
        combo.set_job('j', id='j', status='running', created_at=0, titles=[], mode='auto')
        combo.run('j', videos, [first, second], self.channel, 5, 'auto', False,
                  wait=lambda project_id: {'status': 'imported'})
        job = combo.JOBS['j']
        self.assertIn(job['status'], ('rendering', 'done'), job['message'])
        p = production.project(job['project_id'])
        doc = p['document']
        self.assertEqual((doc['source']['width'], doc['source']['height']), (1920, 1080))
        self.assertAlmostEqual(doc['source']['duration'], 15, delta=0.3)
        self.assertEqual(len(doc['clips']), 3)
        self.assertEqual(doc['credit'], '출처. 작가A · 작가B (CC BY)')
        self.assertIn('https://www.youtube.com/watch?v=bbbbbbbbbbb', doc['post_caption'])
        self.assertIn('CC BY 3.0', doc['post_caption'])
        self.assertTrue(p['title'].startswith('[모음] 첫 영상 + 둘째 영상'))
        self.assertTrue(production.process_next_render())
        combo.sync()
        self.assertEqual(combo.JOBS['j']['status'], 'done')
        self.assertEqual(json.loads(subprocess.check_output(
            ['ffprobe', '-v', 'error', '-show_entries', 'stream=width,height', '-select_streams', 'v:0', '-of', 'json',
             str(production.asset(job['project_id'], 'output'))]))['streams'][0], {'width': 1080, 'height': 1920})

    def test_editor_mode_stops_before_render_and_failed_imports_are_skipped(self):
        only = self.source('one', '640x360', 30, True)
        videos = [{'id': 'aaaaaaaaaaa', 'title': '하나', 'channel': 'A'}, {'id': 'ccccccccccc', 'title': '실패', 'channel': 'C'}]
        combo.set_job('k', id='k', status='running', created_at=0, titles=[], mode='editor')
        combo.run('k', videos, [only, 'missing'], self.channel, 6, 'editor', False,
                  wait=lambda project_id: {'status': 'imported' if project_id == only else 'error'})
        job = combo.JOBS['k']
        self.assertEqual(job['status'], 'done', job['message'])
        p = production.project(job['project_id'])
        self.assertNotIn(p['status'], ('rendering', 'completed'))
        self.assertEqual(len(p['document']['clips']), 3)  # three moments from the one video that arrived
        self.assertEqual(p['document']['credit'], '출처. A (CC BY)')
        combo.set_job('m', id='m', status='running', created_at=0, titles=[], mode='auto')
        combo.run('m', videos[1:], ['missing'], self.channel, 6, 'auto', False, wait=lambda _: {'status': 'error'})
        self.assertIn('하나도', combo.JOBS['m']['message'])


if __name__ == '__main__':
    unittest.main()
