import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import cc_library
import production
import remake
import share_import

FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


class RouteTests(unittest.TestCase):
    def test_new_platform_links_are_recognised(self):
        self.assertEqual(share_import.classify('https://www.instagram.com/reel/DAbc123xyz/?igsh=x'),
                         ('Instagram', 'https://www.instagram.com/reel/DAbc123xyz/', False))
        self.assertEqual(share_import.classify('https://www.instagram.com/someone/p/Cxyz12345/')[1],
                         'https://www.instagram.com/reel/Cxyz12345/')
        self.assertEqual(share_import.classify('https://www.tiktok.com/@a.b/video/7301234567890123456?lang=ko'),
                         ('TikTok', 'https://www.tiktok.com/@a.b/video/7301234567890123456', False))
        self.assertEqual(share_import.classify('https://vm.tiktok.com/ZMabc123/')[0], 'TikTok')
        with self.assertRaises(ValueError):
            share_import.classify('https://www.instagram.com/someone/')

    def test_non_youtube_links_are_always_remade(self):
        result = remake.route('이거 봐 https://www.tiktok.com/@a/video/7301234567890123456', youtube=None)
        self.assertEqual((result['route'], result['platform']), ('remake', 'TikTok'))

    def test_youtube_license_decides_the_lane(self):
        def youtube(license_):
            return lambda endpoint, params: {'items': [{'id': 'dQw4w9WgXcQ', 'snippet': {'title': 't', 'channelTitle': 'c'},
                                                       'statistics': {}, 'contentDetails': {'duration': 'PT1M'},
                                                       'status': {'license': license_}}]}
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'DB', Path(folder) / 'db.sqlite'):
            app.init()
            cc = remake.route('https://youtu.be/dQw4w9WgXcQ', youtube('creativeCommon'))
            self.assertEqual((cc['route'], cc['video_id']), ('cc', 'dQw4w9WgXcQ'))
            self.assertEqual(cc_library.verify('dQw4w9WgXcQ', youtube('creativeCommon'))['license'], 'creativeCommon')
            standard = remake.route('https://www.youtube.com/shorts/dQw4w9WgXcQ', youtube('youtube'))
            self.assertEqual(standard['route'], 'remake')
        self.assertEqual(remake.route('https://youtu.be/dQw4w9WgXcQ', None)['route'], 'remake')


class PlanTests(unittest.TestCase):
    def test_blueprint_beats_are_back_to_back_and_not_too_short(self):
        data = {'summary': 's', 'hook': 'h', 'mood': '없는값', 'beats': [
            {'start': 5, 'end': 9, 'role': '전개', 'shot': 'b', 'technique': 't'},
            {'start': 0.4, 'end': 3, 'role': '훅', 'shot': 'a', 'technique': 't'},
            {'start': 5.5, 'end': 6, 'role': '반전', 'shot': 'tiny', 'technique': 't'},
            {'start': 12, 'end': 99, 'role': '???', 'shot': 'c', 'technique': 't'}]}
        plan = remake.normalize_blueprint(data, 20)
        beats = plan['beats']
        self.assertEqual([b['role'] for b in beats], ['훅', '전개', '전개'])
        self.assertEqual(beats[0]['start'], 0)
        self.assertEqual([b['end'] for b in beats], [5, 12, 20])
        self.assertEqual(plan['mood'], '잔잔')
        self.assertEqual(len(remake.normalize_blueprint({}, 9)['beats']), 3)

    def test_fit_keeps_proportions_and_hits_the_target(self):
        beats = [{'start': 0, 'end': 2, 'role': '훅'}, {'start': 2, 'end': 8, 'role': '전개'},
                 {'start': 8, 'end': 10, 'role': '결말'}]
        fitted = remake.fit(beats, 30)
        self.assertEqual([(b['start'], b['end']) for b in fitted], [(0, 6), (6, 24), (24, 30)])
        self.assertEqual(remake.target_length(0, 75), 60)
        self.assertEqual(remake.target_length(0, 4), remake.MIN_LENGTH)
        self.assertEqual(remake.target_length(20, 75), 20)

    def test_script_fills_missing_materials_and_refuses_an_empty_script(self):
        beats = [{'start': 0, 'end': 3, 'role': '훅'}, {'start': 3, 'end': 9, 'role': '결말'}]
        script = remake.normalize_script({'headline': '제목', 'beats': [
            {'index': 1, 'narration': '끝', 'material': 7}, {'index': 0, 'narration': '시작', 'material': 1},
            {'index': 0, 'narration': '중복', 'material': 0}]}, beats, [{}, {}])
        self.assertEqual([(b['narration'], b['material']) for b in script['beats']], [('시작', 1), ('끝', 1)])
        with self.assertRaisesRegex(ValueError, '대본'):
            remake.normalize_script({'beats': []}, beats, [{}])

    def test_assign_never_reuses_a_moment_and_skips_too_short_footage(self):
        lines = [{'start': 0, 'end': 4, 'material': 0}, {'start': 4, 'end': 8, 'material': 0},
                 {'start': 8, 'end': 14, 'material': 1}]
        materials = [{'duration': 30, 'starts': [10, 11]}, {'duration': 3, 'starts': [0]}]
        picks = remake.assign(lines, materials)
        self.assertEqual([p[0] for p in picks], [0, 0, 0])  # the 3 s clip cannot hold a 6 s beat
        starts = [p[1] for p in picks]
        self.assertEqual(starts[0], 10)
        for a in range(3):
            for b in range(a + 1, 3):
                self.assertGreaterEqual(abs(starts[a] - starts[b]), 4)
        self.assertEqual([p[2] for p in picks], [4, 4, 6])

    def test_bad_requests_are_refused(self):
        link = 'https://www.tiktok.com/@a/video/7301234567890123456'
        for data, text in (({'link': 'hello', 'topic': '주제'}, '링크'), ({'link': link, 'topic': 'x'}, '주제'),
                           ({'link': link, 'topic': '주제', 'mode': 'x'}, '방식'),
                           ({'link': link, 'topic': '주제', 'length': 25}, '길이'),
                           ({'link': link, 'topic': '주제', 'video_ids': list('abcdef')}, '5개')):
            with self.assertRaisesRegex(ValueError, text):
                remake.options(data)
        self.assertEqual(remake.options({'link': link, 'topic': '  겨울  배터리 '})['query'], '겨울 배터리')

    def test_popost_prompt_names_link_topic_and_beats(self):
        text = remake.popost_prompt('https://x', '내 주제', {'beats': [{'role': '훅', 'start': 0, 'end': 3}]})
        self.assertIn('참고 영상: https://x', text)
        self.assertIn('내 콘텐츠: 내 주제', text)
        self.assertIn('훅(3초)', text)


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
        remake.JOBS.clear()
        self.channel = production.create_channel({'name': '채널'})

    def video(self, name, seconds, audio=True, size='640x360'):
        path = self.root / f'{name}.mp4'
        args = ['-f', 'lavfi', '-i', f'testsrc=s={size}:r=25:d={seconds}']
        if audio:
            args += ['-f', 'lavfi', '-i', f'sine=frequency=500:duration={seconds}', '-shortest', '-c:a', 'aac']
        subprocess.run(['ffmpeg', '-v', 'error', *args, '-c:v', 'libx264', str(path)], check=True,
                       capture_output=True, timeout=60)
        return path

    def material(self, name, seconds):
        path = self.video(name, seconds)
        project = production.create_project({'title': name, 'channel_id': self.channel})
        with path.open('rb') as stream:
            production.upload(project, stream, path.stat().st_size)
        return project

    def test_reference_structure_and_cc_footage_make_a_new_short(self):
        reference = self.video('reference', 12, size='360x640')
        materials = [self.material('m1', 40), self.material('m2', 25)]
        videos = [{'id': 'aaaaaaaaaaa', 'title': '소재 하나', 'channel': '작가A'},
                  {'id': 'bbbbbbbbbbb', 'title': '소재 둘', 'channel': '작가B'}]
        blueprint = {'summary': '요약', 'why': ['첫 장면이 셈'], 'hook': '질문으로 시작', 'mood': '신남', 'beats': [
            {'start': 0, 'end': 3, 'role': '훅', 'shot': '클로즈업', 'technique': '궁금증'},
            {'start': 3, 'end': 9, 'role': '전개', 'shot': '빠른 컷', 'technique': '정보'},
            {'start': 9, 'end': 12, 'role': '결말', 'shot': '정면', 'technique': '한마디'}]}
        script = {'headline': '배터리 살리는 법', 'post_caption': '겨울 배터리 #자동차', 'mood': '잔잔',
                  'facts_to_check': ['영하 10도에서 30% 감소'], 'beats': [
                      {'index': 0, 'narration': '겨울에 차가 안 걸린다면?', 'material': 0},
                      {'index': 1, 'narration': '배터리는 추위에 약합니다', 'material': 1},
                      {'index': 2, 'narration': '오늘 바로 확인하세요', 'material': 0}]}
        asked, voiced = [], []

        def ask(parts, schema, label, timeout=300):
            asked.append(parts)
            return blueprint if schema is remake.BLUEPRINT_SCHEMA else script

        started = iter(materials)
        opts = remake.options({'link': 'https://www.instagram.com/reel/DAbc123xyz/', 'topic': '겨울 자동차 배터리',
                               'length': 20, 'mode': 'auto', 'channel_id': self.channel})
        remake.set_job('r', id='r', status='running', created_at=0, mode='auto', topic=opts['topic'])
        with patch.object(remake, 'fetch_reference', lambda o, w, p, s: (reference, production.probe(reference))), \
                patch.object(remake, 'ask', ask), patch.object(remake, 'pick_materials', lambda o, y: videos), \
                patch.object(cc_library, 'start', lambda *a, **k: {'project_id': next(started)}):
            remake.run('r', opts, None, None, None, wait=lambda _: {'status': 'imported'},
                       automate_voice=lambda pid, mood: voiced.append((pid, mood)))
        job = remake.JOBS['r']
        self.assertIn(job['status'], ('rendering', 'done'), job['message'])
        self.assertIn('inline_data', asked[0][0])  # the reference was shown to Gemini once
        self.assertNotIn('inline_data', asked[1][0])  # the script call gets text only
        self.assertIn('겨울 자동차 배터리', asked[1][0]['text'])
        p = production.project(job['project_id'])
        doc = p['document']
        self.assertTrue(p['title'].startswith('[새로 만들기] 배터리 살리는 법'))
        self.assertAlmostEqual(doc['source']['duration'], 20, delta=0.3)
        self.assertEqual([(c['start'], c['end']) for c in doc['clips']], [(0, 5), (5, 15), (15, 20)])
        self.assertEqual([c['text'] for c in doc['cues']], ['겨울에 차가 안 걸린다면?', '배터리는 추위에 약합니다', '오늘 바로 확인하세요'])
        self.assertEqual(doc['credit'], '출처. 작가A · 작가B (CC BY)')
        self.assertIn('https://www.youtube.com/watch?v=bbbbbbbbbbb', doc['post_caption'])
        self.assertNotIn('instagram.com', doc['post_caption'])
        self.assertIn('instagram.com/reel/DAbc123xyz', doc['context'])
        self.assertIn('영하 10도', doc['context'])
        self.assertEqual(doc['remake']['blueprint']['hook'], '질문으로 시작')
        self.assertEqual(voiced, [(job['project_id'], '잔잔')])
        self.assertIn('DAbc123xyz', job['popost_prompt'])
        self.assertTrue(production.process_next_render())
        remake.sync()
        self.assertEqual(remake.JOBS['r']['status'], 'done')
        self.assertEqual(json.loads(subprocess.check_output(
            ['ffprobe', '-v', 'error', '-show_entries', 'stream=width,height', '-select_streams', 'v:0', '-of', 'json',
             str(production.asset(job['project_id'], 'output'))]))['streams'][0], {'width': 1080, 'height': 1920})

    def test_failed_reference_download_stops_without_a_project(self):
        def fail(*_):
            raise ValueError('참고 영상을 받지 못했어요.')
        remake.set_job('f', id='f', status='running', created_at=0, mode='auto', topic='t')
        opts = remake.options({'link': 'https://www.tiktok.com/@a/video/7301234567890123456', 'topic': '주제'})
        with patch.object(remake, 'fetch_reference', fail):
            remake.run('f', opts, None, None, None)
        self.assertEqual(remake.JOBS['f']['status'], 'error')
        self.assertFalse(remake.JOBS['f'].get('project_id'))


if __name__ == '__main__':
    unittest.main()
