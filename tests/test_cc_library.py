import datetime as dt
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import cc_library
import media_worker
import production
import project_import
import share_import


def item(video_id, views, license_='creativeCommon', channel='원작자 채널', published='2026-11-01T00:00:00Z', channel_id='UC1'):
    return {'id': video_id,
            'snippet': {'title': f'영상 {video_id}', 'channelTitle': channel, 'channelId': channel_id,
                        'publishedAt': published, 'defaultAudioLanguage': 'ko',
                        'thumbnails': {'high': {'url': f'https://i.ytimg.com/vi/{video_id}/hq.jpg'}}},
            'statistics': {'viewCount': str(views), 'likeCount': '10'},
            'contentDetails': {'duration': 'PT4M5S'},
            'status': {'license': license_}}


class FakeYouTube:
    def __init__(self, videos, channels=None):
        self.videos = {v['id']: v for v in videos}
        self.channels = {'UC1': {'subscriberCount': '1000', 'hiddenSubscriberCount': False}} if channels is None else channels
        self.calls = []

    def __call__(self, endpoint, params):
        self.calls.append((endpoint, dict(params)))
        if endpoint == 'channels':
            return {'items': [{'id': key, 'statistics': self.channels[key]}
                              for key in params['id'].split(',') if key in self.channels]}
        if endpoint == 'search':
            return {'items': [{'id': {'videoId': key}} for key in self.videos]}
        return {'items': [self.videos[key] for key in params['id'].split(',') if key in self.videos]}


class CCTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for target, attribute, path in ((app, 'DB', root / 'db.sqlite'), (production, 'PROJECT_ROOT', root / 'projects')):
            changed = patch.object(target, attribute, path)
            changed.start()
            self.addCleanup(changed.stop)
        app.init()
        self.channel = production.create_channel({'name': 'CC 채널', 'language': 'ko'})
        self.api = FakeYouTube([item('AAAAAAAAAA1', 500), item('BBBBBBBBBB2', 9000), item('CCCCCCCCCC3', 70000, 'youtube')])

    def test_duration_parsing(self):
        self.assertEqual(cc_library.duration_seconds('PT1H2M3S'), 3723)
        self.assertEqual(cc_library.duration_seconds('PT45S'), 45)
        self.assertEqual(cc_library.duration_seconds('P1D'), 86400)
        self.assertIsNone(cc_library.duration_seconds(''))
        self.assertIsNone(cc_library.duration_seconds('PT'))

    def test_search_filters_license_and_uses_cache(self):
        result = cc_library.search({'q': '강아지', 'days': 30, 'region': 'KR', 'language': 'ko'}, self.api)
        self.assertEqual(sorted(result['video_ids']), ['AAAAAAAAAA1', 'BBBBBBBBBB2'])
        self.assertEqual(result['dropped'], 1)
        self.assertEqual(result['units'], 102)
        search = self.api.calls[0][1]
        self.assertEqual((search['videoLicense'], search['order'], search['type']), ('creativeCommon', 'viewCount', 'video'))
        self.assertEqual((search['regionCode'], search['relevanceLanguage'], search['q']), ('KR', 'ko', '강아지'))
        self.assertTrue(search['publishedAfter'].endswith('Z'))
        self.assertEqual(self.api.calls[1][1]['part'], 'snippet,statistics,contentDetails,status')
        again = cc_library.search({'q': '강아지', 'days': 30, 'region': 'KR', 'language': 'ko'}, self.api)
        self.assertTrue(again['cached'])
        self.assertEqual(len(self.api.calls), 3)
        cc_library.search({'q': '강아지', 'days': 30, 'region': 'KR', 'language': 'ko'}, self.api, force=True)
        self.assertEqual(len(self.api.calls), 5)  # subscriber counts are reused for a day

    def test_state_lists_only_cc_and_counts_quota(self):
        result = cc_library.search({'days': 0}, self.api)
        self.assertNotIn('publishedAfter', self.api.calls[0][1])
        self.assertNotIn('q', self.api.calls[0][1])
        state = cc_library.state(result['key'])
        self.assertEqual({v['id'] for v in state['videos']}, {'AAAAAAAAAA1', 'BBBBBBBBBB2'})
        video = next(v for v in state['videos'] if v['id'] == 'BBBBBBBBBB2')
        self.assertEqual((video['views'], video['duration'], video['language']), (9000, 245, 'ko'))
        self.assertIn('CC BY 3.0', video['attribution'])
        self.assertIn('https://www.youtube.com/watch?v=BBBBBBBBBB2', video['attribution'])
        self.assertEqual(state['units_24h'], 102)
        self.assertEqual((video['subscribers'], video['ratio']), (1000, 9.0))

    def test_views_per_subscriber_and_unknown_counts(self):
        api = FakeYouTube([item('AAAAAAAAAA1', 50000, channel_id='UCsmall'), item('BBBBBBBBBB2', 90000, channel_id='UChidden'),
                           item('CCCCCCCCCC3', 7000, channel_id='UCgone'), item('DDDDDDDDDD4', 300, channel_id='UCzero'),
                           item('EEEEEEEEEE5', 123456, channel_id='UCbig')],
                          {'UCsmall': {'subscriberCount': '2000'}, 'UChidden': {'hiddenSubscriberCount': True},
                           'UCzero': {'subscriberCount': '0'}, 'UCbig': {'subscriberCount': '1000000'}})
        result = cc_library.search({'days': 0}, api)
        self.assertEqual([c[0] for c in api.calls], ['search', 'videos', 'channels'])
        self.assertEqual(sorted(api.calls[2][1]['id'].split(',')), ['UCbig', 'UCgone', 'UChidden', 'UCsmall', 'UCzero'])
        videos = {v['id']: v for v in cc_library.state(result['key'])['videos']}
        self.assertEqual(videos['AAAAAAAAAA1']['ratio'], 25.0)
        self.assertEqual(videos['EEEEEEEEEE5']['ratio'], 0.12)
        hidden = videos['BBBBBBBBBB2']
        self.assertEqual((hidden['subscribers'], hidden['subscribers_hidden'], hidden['ratio']), (None, True, None))
        gone = videos['CCCCCCCCCC3']
        self.assertEqual((gone['subscribers'], gone['subscribers_hidden'], gone['ratio']), (None, False, None))
        self.assertEqual((videos['DDDDDDDDDD4']['subscribers'], videos['DDDDDDDDDD4']['ratio']), (0, None))

    def test_channel_lookup_failure_keeps_search(self):
        def failing(endpoint, params):
            if endpoint == 'channels':
                raise ValueError('quota')
            return self.api(endpoint, params)
        result = cc_library.search({'days': 0}, failing)
        self.assertEqual(sorted(result['video_ids']), ['AAAAAAAAAA1', 'BBBBBBBBBB2'])
        self.assertTrue(all(v['ratio'] is None for v in cc_library.state(result['key'])['videos']))
        again = cc_library.search({'days': 0}, self.api)  # cached result fills the missing counts once
        self.assertTrue(again['cached'])
        self.assertEqual(again['units'], 1)
        self.assertTrue(all(v['ratio'] is not None for v in cc_library.state(result['key'])['videos']))
        self.assertEqual(cc_library.search({'days': 0}, self.api)['units'], 0)

    def test_invalid_conditions_are_rejected(self):
        for bad in ({'days': 2}, {'region': 'XX'}, {'duration': 'long'}, {'pages': 4}, {'q': 'x' * 101}, {'days': 'a'}):
            with self.assertRaises(ValueError):
                cc_library.query(bad)

    def start(self, video_id='BBBBBBBBBB2', mode='editor'):
        with patch.object(project_import, 'start', return_value={'status': 'queued'}) as importer:
            result = cc_library.start({'video_id': video_id, 'channel_id': self.channel, 'mode': mode}, self.api,
                                      Path('worker.py'), Path('python'), spawn=False)
        return result, importer

    def test_start_creates_credited_youtube_project(self):
        cc_library.search({}, self.api)
        result, importer = self.start()
        importer.assert_called_once()
        doc = production.project(result['project_id'])['document']
        record = doc['share_import']
        self.assertEqual((record['platform'], record['share_url']), ('YouTube', 'https://www.youtube.com/watch?v=BBBBBBBBBB2'))
        self.assertIn('creativeCommon', record['rights_note'])
        self.assertEqual(doc['credit'], '출처. 원작자 채널 (CC BY)')
        self.assertIn('원작자: 원작자 채널', doc['post_caption'])
        self.assertIn('creativecommons.org/licenses/by/3.0', doc['post_caption'])
        self.assertEqual(cc_library.state()['jobs'][0]['status'], 'done')

    def test_start_refuses_non_cc_and_unknown_videos(self):
        cc_library.search({}, self.api)
        with self.assertRaisesRegex(ValueError, '크리에이티브 커먼즈'):
            cc_library.verify('CCCCCCCCCC3', self.api)
        with self.assertRaisesRegex(ValueError, '먼저 검색'):
            cc_library.verify('ZZZZZZZZZZ9', self.api)
        with self.assertRaisesRegex(ValueError, '잘못된'):
            cc_library.verify('../../etc', self.api)

    def test_stale_license_is_rechecked_before_use(self):
        cc_library.search({}, self.api)
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).isoformat()
        with app.connect() as con:
            con.execute('UPDATE cc_videos SET checked_at=?', (old,))
        self.api.videos['BBBBBBBBBB2']['status']['license'] = 'youtube'  # creator switched back
        with self.assertRaisesRegex(ValueError, '크리에이티브 커먼즈'):
            cc_library.verify('BBBBBBBBBB2', self.api)

    def test_auto_short_cuts_highlight_and_renders(self):
        cc_library.search({}, self.api)
        result, _ = self.start(mode='auto')
        ident = result['project_id']
        self.assertEqual(cc_library.state()['jobs'][0]['status'], 'running')

        def imported(project_id):
            p = production.project(project_id)
            p['document']['source'] = {'filename': 'x.source', 'duration': 245.0, 'width': 1920, 'height': 1080, 'audio': True}
            p['document']['share_import']['status'] = 'imported'
            production.store(p)
            return p['document']['share_import']

        with patch('highlights.suggest', return_value={'candidates': [{'start': 40.0, 'duration': 22.0}]}), \
             patch.object(production, 'start_render', return_value={'status': 'queued'}) as render:
            cc_library.auto_short(ident, wait=imported)
        render.assert_called_once_with(ident)
        p = production.project(ident)
        self.assertEqual(p['status'], 'approved')
        self.assertEqual(p['document']['clips'], [{'start': 40.0, 'end': 62.0}])
        job = cc_library.state()['jobs'][0]
        self.assertIn('영상을 만드는 중', job['message'])
        p['status'] = 'completed'
        production.store(p)
        cc_library.sync_render_status()
        self.assertEqual(cc_library.state()['jobs'][0]['status'], 'done')

    def test_auto_short_reports_failed_import(self):
        cc_library.search({}, self.api)
        result, _ = self.start(mode='auto')
        cc_library.auto_short(result['project_id'], wait=lambda _: {'status': 'error', 'message': '연결 실패.'})
        job = cc_library.state()['jobs'][0]
        self.assertEqual(job['status'], 'error')
        self.assertIn('직접 올릴 수', job['message'])


class YouTubeLinkTests(unittest.TestCase):
    def test_youtube_links_become_watch_urls(self):
        for link in ('https://www.youtube.com/watch?v=BBBBBBBBBB2&t=3', 'https://youtu.be/BBBBBBBBBB2',
                     'https://m.youtube.com/shorts/BBBBBBBBBB2'):
            self.assertEqual(share_import.classify(link), ('YouTube', 'https://www.youtube.com/watch?v=BBBBBBBBBB2', False))
        for bad in ('https://www.youtube.com/@channel', 'https://www.youtube.com/watch?v=short', 'https://evil.com/watch?v=BBBBBBBBBB2'):
            with self.assertRaises(ValueError):
                share_import.classify(bad)

    def test_youtube_download_height_stays_under_size_limit(self):
        self.assertEqual(media_worker.youtube_height(60), 1080)
        self.assertEqual(media_worker.youtube_height(600), 720)
        self.assertEqual(media_worker.youtube_height(3600), 360)


class CCRouteTests(unittest.TestCase):
    setUp_db = CCTests.setUp

    def setUp(self):
        self.setUp_db()
        self.server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None):
        con = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        con.request(method, path, body=json.dumps(body) if body is not None else None, headers={'Content-Type': 'application/json'})
        response = con.getresponse()
        data = json.loads(response.read() or b'{}')
        con.close()
        return response.status, data

    def test_search_and_state_routes(self):
        with patch.dict('os.environ', {}, clear=True):
            status, data = self.request('POST', '/api/cc/search', {})
        self.assertEqual(status, 400)
        self.assertIn('YOUTUBE_API_KEY', data['error'])
        with patch.dict('os.environ', {'YOUTUBE_API_KEY': 'test'}), patch.object(app, 'youtube', side_effect=self.api):
            status, data = self.request('POST', '/api/cc/search', {'q': 'cat'})
        self.assertEqual(status, 200)
        status, data = self.request('GET', '/api/cc/state?key=' + data['key'])
        self.assertEqual((status, len(data['videos'])), (200, 2))
        con = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        con.request('GET', '/cc.js')
        self.assertEqual(con.getresponse().status, 200)
        con.close()


if __name__ == '__main__':
    unittest.main()
