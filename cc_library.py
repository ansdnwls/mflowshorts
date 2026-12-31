"""YouTube Creative Commons dashboard: find CC BY videos, verify the license, turn one into a Short.

Quota (YouTube Data API, 10,000 units a day by default):
  search.list = 100 units per page of 50, videos.list = 1 unit per 50 ids,
  channels.list = 1 unit per 50 channels (subscriber counts for the views-per-subscriber sort).
Search results are cached for CACHE_HOURS so reloading the dashboard costs nothing.
"""
import datetime as dt
import hashlib
import json
import re
import threading
import time
import traceback

import highlights
import production
import project_import
import share_import

UTC = dt.timezone.utc
CONNECT = None
CACHE_HOURS = 6
LICENSE_RECHECK_HOURS = 24
SEARCH_UNITS, VIDEOS_UNITS, CHANNELS_UNITS = 100, 1, 1
CHANNEL_RECHECK_HOURS = 24
DAYS = (0, 1, 3, 7, 14, 30, 90, 365)
REGIONS = ('ALL', 'KR', 'US', 'JP', 'TW', 'GB', 'IN')
LANGUAGES = ('', 'ko', 'en', 'ja', 'zh', 'es')
DURATIONS = ('short', 'medium', 'any')  # short: under 4 min, medium: 4-20 min
CC_BY = 'https://creativecommons.org/licenses/by/3.0/'
IMPORT_WAIT = 420  # seconds; project_import allows 80 s metadata + 240 s download
JOB_LIMIT = 2


def init(connect):
    global CONNECT
    CONNECT = connect
    with CONNECT() as con:
        con.executescript('''CREATE TABLE IF NOT EXISTS cc_videos (
            id TEXT PRIMARY KEY, title TEXT, channel TEXT, channel_id TEXT, published TEXT,
            views INTEGER, likes INTEGER, comments INTEGER, duration REAL, thumbnail TEXT,
            language TEXT, license TEXT, licensed_at TEXT, checked_at TEXT);
          CREATE TABLE IF NOT EXISTS cc_searches (key TEXT PRIMARY KEY, query TEXT, video_ids TEXT,
            units INTEGER, fetched_at TEXT);
          CREATE TABLE IF NOT EXISTS cc_jobs (project_id TEXT PRIMARY KEY, video_id TEXT, mode TEXT,
            status TEXT, message TEXT, created_at TEXT, updated_at TEXT);
          CREATE TABLE IF NOT EXISTS cc_channels (id TEXT PRIMARY KEY, subscribers INTEGER,
            hidden INTEGER, checked_at TEXT);''')


def now():
    return dt.datetime.now(UTC).isoformat()


def duration_seconds(value):
    """ISO 8601 duration from contentDetails (PT1H2M3S) in seconds; None when absent."""
    match = re.fullmatch(r'P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?', str(value or ''))
    if not match or not value or value in ('P', 'PT'):
        return None
    d, h, m, s = (int(x or 0) for x in match.groups())
    return float(((d * 24 + h) * 60 + m) * 60 + s)


def query(data):
    """Validated search conditions. Raises ValueError with a message for the dashboard."""
    q = re.sub(r'\s+', ' ', str(data.get('q', ''))).strip()
    if len(q) > 100:
        raise ValueError('검색어는 100자 이내로 입력하세요.')
    try:
        days, pages = int(data.get('days', 30)), int(data.get('pages', 1))
    except (TypeError, ValueError):
        raise ValueError('기간과 검색 개수를 확인하세요.') from None
    region, language = str(data.get('region', 'ALL')), str(data.get('language', ''))
    length = str(data.get('duration', 'medium'))
    if days not in DAYS or pages not in (1, 2, 3) or region not in REGIONS or language not in LANGUAGES or length not in DURATIONS:
        raise ValueError('검색 조건(기간·지역·언어·길이·개수)을 다시 선택하세요.')
    return {'q': q, 'days': days, 'region': region, 'language': language, 'duration': length, 'pages': pages}


def cache_key(conditions):
    return hashlib.sha256(json.dumps(conditions, sort_keys=True).encode()).hexdigest()[:24]


def search(data, youtube, force=False):
    """Search CC videos by view count. Uses the cached result for CACHE_HOURS unless force."""
    conditions = query(data)
    key = cache_key(conditions)
    with CONNECT() as con:
        cached = con.execute('SELECT * FROM cc_searches WHERE key=?', (key,)).fetchone()
    if cached and not force and (dt.datetime.now(UTC) - dt.datetime.fromisoformat(cached['fetched_at'])).total_seconds() < CACHE_HOURS * 3600:
        ids = json.loads(cached['video_ids'])
        try:  # results saved before subscriber counts existed get them once, for 1 unit per 50 channels
            units = channels(channel_ids(ids), youtube)
        except ValueError:
            units = 0
        if units:
            with CONNECT() as con:
                con.execute('UPDATE cc_searches SET units=units+? WHERE key=?', (units, key))
        return {'key': key, 'cached': True, 'video_ids': ids, 'units': units,
                'fetched_at': cached['fetched_at']}
    params = {'part': 'id', 'type': 'video', 'videoLicense': 'creativeCommon', 'order': 'viewCount',
              'maxResults': 50, 'videoDuration': conditions['duration'], 'fields': 'nextPageToken,items/id/videoId'}
    if conditions['q']:
        params['q'] = conditions['q']
    if conditions['days']:
        since = dt.datetime.now(UTC) - dt.timedelta(days=conditions['days'])
        params['publishedAfter'] = since.replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    if conditions['region'] != 'ALL':
        params['regionCode'] = conditions['region']
    if conditions['language']:
        params['relevanceLanguage'] = conditions['language']
    found, token, units = [], None, 0
    for _ in range(conditions['pages']):
        page = youtube('search', {**params, **({'pageToken': token} if token else {})})
        units += SEARCH_UNITS
        for item in page.get('items', []):
            video_id = (item.get('id') or {}).get('videoId')
            if video_id and video_id not in found:
                found.append(video_id)
        token = page.get('nextPageToken')
        if not token:
            break
    verified, extra = refresh(found, youtube)
    units += extra
    try:
        units += channels(channel_ids(verified), youtube)
    except ValueError:
        pass  # the search still works; the ratio column shows 확인 불가
    stamp = now()
    with CONNECT() as con:
        con.execute('INSERT OR REPLACE INTO cc_searches VALUES (?,?,?,?,?)',
                    (key, json.dumps(conditions, ensure_ascii=False), json.dumps(verified), units, stamp))
    return {'key': key, 'cached': False, 'video_ids': verified, 'units': units, 'fetched_at': stamp,
            'dropped': len(found) - len(verified)}


def refresh(video_ids, youtube):
    """Fetch stats and license for ids; store and return only the ones YouTube marks creativeCommon."""
    verified, units, stamp = [], 0, now()
    for offset in range(0, len(video_ids), 50):
        batch = video_ids[offset:offset + 50]
        result = youtube('videos', {'part': 'snippet,statistics,contentDetails,status', 'id': ','.join(batch)})
        units += VIDEOS_UNITS
        for video in result.get('items', []):
            if save(video, stamp):
                verified.append(video['id'])
    return verified, units


def save(video, stamp):
    """Store one videos.list item. Returns True only for a verified Creative Commons license."""
    snippet, stats = video.get('snippet') or {}, video.get('statistics') or {}
    license_ = (video.get('status') or {}).get('license', '')
    number = lambda key: int(stats[key]) if str(stats.get(key, '')).isdigit() else None
    thumbs = snippet.get('thumbnails') or {}
    thumb = (thumbs.get('high') or thumbs.get('medium') or thumbs.get('default') or {}).get('url', '')
    language = snippet.get('defaultAudioLanguage') or snippet.get('defaultLanguage') or ''
    with CONNECT() as con:
        old = con.execute('SELECT license,licensed_at FROM cc_videos WHERE id=?', (video['id'],)).fetchone()
        licensed_at = stamp if license_ == 'creativeCommon' else (old['licensed_at'] if old else None)
        con.execute('''INSERT OR REPLACE INTO cc_videos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (video['id'], str(snippet.get('title', ''))[:300], str(snippet.get('channelTitle', ''))[:200],
                     str(snippet.get('channelId', ''))[:100], snippet.get('publishedAt'), number('viewCount'),
                     number('likeCount'), number('commentCount'),
                     duration_seconds((video.get('contentDetails') or {}).get('duration')),
                     thumb[:2048], str(language)[:20], license_, licensed_at, stamp))
    return license_ == 'creativeCommon'


def channel_ids(video_ids):
    if not video_ids:
        return []
    with CONNECT() as con:
        marks = ','.join('?' * len(video_ids))
        rows = con.execute(f'SELECT DISTINCT channel_id FROM cc_videos WHERE id IN ({marks})', list(video_ids))
        return [row['channel_id'] for row in rows if row['channel_id']]


def channels(ids, youtube, force=False):
    """Store subscriber counts for channels not checked in CHANNEL_RECHECK_HOURS. Returns API units used.

    YouTube omits subscriberCount when the owner hides it (hiddenSubscriberCount); that is kept as
    unknown, never guessed. Public counts are rounded by YouTube to three significant figures.
    """
    since = (dt.datetime.now(UTC) - dt.timedelta(hours=CHANNEL_RECHECK_HOURS)).isoformat()
    with CONNECT() as con:
        fresh = {row['id'] for row in con.execute('SELECT id FROM cc_channels WHERE checked_at>=?', (since,))}
    todo = list(dict.fromkeys(i for i in ids if i and (force or i not in fresh)))
    units, stamp = 0, now()
    for offset in range(0, len(todo), 50):
        batch = todo[offset:offset + 50]
        result = youtube('channels', {'part': 'statistics', 'id': ','.join(batch), 'maxResults': 50})
        units += CHANNELS_UNITS
        found = {item.get('id'): item.get('statistics') or {} for item in result.get('items', [])}
        with CONNECT() as con:
            for channel_id in batch:
                stats = found.get(channel_id)
                count = str((stats or {}).get('subscriberCount', ''))
                hidden = 1 if stats is not None and (stats.get('hiddenSubscriberCount') or not count.isdigit()) else 0
                con.execute('INSERT OR REPLACE INTO cc_channels VALUES (?,?,?,?)',
                            (channel_id, int(count) if count.isdigit() and not hidden else None, hidden, stamp))
    return units


def ratio(views, subscribers):
    """Views divided by subscribers, or None when either is unknown or there are no subscribers."""
    if views is None or not subscribers:
        return None
    value = views / subscribers
    return round(value, 2 if value < 10 else 1)


def watch_url(video_id):
    return share_import.youtube_url(video_id)


def attribution(video):
    """CC BY needs title, author, source and license. This goes into the upload description."""
    return (f"원본 영상: {video['title']}\n원작자: {video['channel']}\n출처: {watch_url(video['id'])}\n"
            f"라이선스: 크리에이티브 커먼즈 저작자 표시(CC BY 3.0) {CC_BY}\n"
            '원본을 잘라 자막·제목을 더해 세로 영상으로 편집했습니다.')


def credit(channel):
    suffix = ' (CC BY)'
    line = production.credit_line(channel)
    return line[:60 - len(suffix)].rstrip() + suffix if line else ''


def state(key=''):
    """Dashboard snapshot: videos of the chosen search (or every verified video), jobs, quota use."""
    with CONNECT() as con:
        searches = [dict(row) for row in con.execute('SELECT * FROM cc_searches ORDER BY fetched_at DESC LIMIT 20')]
        rows = {row['id']: dict(row) for row in con.execute("SELECT * FROM cc_videos WHERE license='creativeCommon'")}
        jobs = [dict(row) for row in con.execute('SELECT * FROM cc_jobs ORDER BY created_at DESC LIMIT 100')]
        subs = {row['id']: dict(row) for row in con.execute('SELECT * FROM cc_channels')}
    chosen = next((s for s in searches if s['key'] == key), None) if key else None
    ids = json.loads(chosen['video_ids']) if chosen else list(rows)
    current = dt.datetime.now(UTC)
    videos = []
    for video_id in ids:
        video = rows.get(video_id)
        if not video:
            continue
        published = video['published']
        try:
            age = max((current - dt.datetime.fromisoformat(published.replace('Z', '+00:00'))).total_seconds() / 86400, 1)
        except (AttributeError, ValueError):
            age = None
        video['views_per_day'] = round(video['views'] / age) if age and video['views'] is not None else None
        channel = subs.get(video['channel_id']) or {}
        video['subscribers'] = channel.get('subscribers')
        video['subscribers_hidden'] = bool(channel.get('hidden'))
        video['ratio'] = ratio(video['views'], video['subscribers'])
        video['url'] = watch_url(video_id)
        video['attribution'] = attribution(video)
        videos.append(video)
    since = (current - dt.timedelta(hours=24)).isoformat()
    used = sum(s['units'] for s in searches if s['fetched_at'] >= since)
    for s in searches:
        s['query'] = json.loads(s['query'])
        s['count'] = len(json.loads(s.pop('video_ids')))
    return {'videos': videos, 'searches': searches, 'jobs': jobs, 'units_24h': used, 'cache_hours': CACHE_HOURS}


def job(project_id, status, message):
    with CONNECT() as con:
        con.execute('UPDATE cc_jobs SET status=?,message=?,updated_at=? WHERE project_id=?',
                    (status, message, now(), project_id))


def verify(video_id, youtube):
    """The stored video, with its license re-checked if the last check is older than a day."""
    if not share_import.YOUTUBE_ID.fullmatch(str(video_id)):
        raise ValueError('잘못된 YouTube 영상 ID입니다.')
    with CONNECT() as con:
        row = con.execute('SELECT * FROM cc_videos WHERE id=?', (video_id,)).fetchone()
    if not row:
        raise ValueError('대시보드에서 검색한 영상만 쇼츠로 만들 수 있어요. 먼저 검색하세요.')
    checked = dt.datetime.fromisoformat(row['checked_at'])
    if (dt.datetime.now(UTC) - checked).total_seconds() > LICENSE_RECHECK_HOURS * 3600:
        refresh([video_id], youtube)
        with CONNECT() as con:
            row = con.execute('SELECT * FROM cc_videos WHERE id=?', (video_id,)).fetchone()
    if row['license'] != 'creativeCommon':
        raise ValueError('이 영상은 지금 크리에이티브 커먼즈 라이선스가 아니에요. 쇼츠로 만들 수 없습니다.')
    return dict(row)


def start(data, youtube, worker, python, spawn=True):
    """Create a production project from a CC video and download it; mode 'auto' also cuts and renders."""
    video = verify(str(data.get('video_id', '')), youtube)
    mode = data.get('mode', 'auto')
    if mode not in ('auto', 'editor'):
        raise ValueError('만들기 방식을 다시 선택하세요.')
    with CONNECT() as con:
        running = con.execute("SELECT project_id FROM cc_jobs WHERE video_id=? AND status IN ('queued','running')",
                              (video['id'],)).fetchone()
        if running:
            return {'project_id': running['project_id'], 'status': 'running', 'message': '이미 만들고 있어요.'}
        if mode == 'auto' and con.execute("SELECT count(*) FROM cc_jobs WHERE status IN ('queued','running')").fetchone()[0] >= JOB_LIMIT:
            raise ValueError(f'자동 생성은 동시에 {JOB_LIMIT}개까지예요. 하나가 끝난 뒤 다시 누르세요.')
    rights = (f"YouTube 크리에이티브 커먼즈 저작자 표시(CC BY 3.0) 영상. {video['licensed_at'][:10]} "
              f"YouTube Data API status.license=creativeCommon 확인. 원작자: {video['channel']}")[:500]
    record = project_import.source_record(watch_url(video['id']), rights)
    project_id = production.create_project({'title': video['title'][:100] or 'CC 쇼츠',
                                            'channel_id': str(data.get('channel_id', ''))}, record)
    production.update_project({'id': project_id, 'credit': credit(video['channel']),
                               'post_caption': attribution(video),
                               'context': f"CC BY 원본: {video['channel']} · {watch_url(video['id'])}"})
    stamp = now()
    with CONNECT() as con:
        con.execute('INSERT INTO cc_jobs VALUES (?,?,?,?,?,?,?)',
                    (project_id, video['id'], mode, 'running', '원본 영상을 받는 중이에요.', stamp, stamp))
    imported = project_import.start(project_id, worker, python)
    if imported.get('status') not in ('queued', 'running', 'imported'):
        job(project_id, 'error', imported.get('message') or '원본을 가져오지 못했어요.')
    elif mode == 'editor':
        job(project_id, 'done', '편집기에서 원본이 들어오면 바로 편집할 수 있어요.')
    elif spawn:
        ai = data.get('ai') is True
        if ai:
            import gemini_ai
            if not gemini_ai.configured():
                job(project_id, 'error', 'Gemini 해설에는 GEMINI_API_KEY가 필요해요. 편집기에서 이어서 만들 수 있어요.')
                return {'project_id': project_id, 'status': 'error', 'message': 'GEMINI_API_KEY가 없어요.'}
        threading.Thread(target=auto_short, args=(project_id,), kwargs={'ai': ai}, daemon=True).start()
    return {'project_id': project_id, 'status': imported.get('status'), 'message': imported.get('message', '')}


def wait_import(project_id, timeout=IMPORT_WAIT, interval=2.0):
    deadline = time.monotonic() + timeout
    while True:
        record = production.project(project_id)['document'].get('share_import') or {}
        if record.get('status') not in ('queued', 'running', 'pending'):
            return record
        if time.monotonic() > deadline:
            return {'status': 'error', 'message': '원본 받기가 시간 안에 끝나지 않았어요.'}
        time.sleep(interval)


def best_range(project_id):
    """Start and length of the strongest highlight; the opening seconds when analysis is impossible."""
    total = float(production.project(project_id)['document']['source'].get('duration') or 0)
    try:
        top = highlights.suggest(project_id, highlights.DEFAULT_LENGTH)['candidates'][0]
        start, length = float(top['start']), float(top['duration'])
    except (ValueError, IndexError, KeyError, OSError):
        start, length = 0.0, highlights.DEFAULT_LENGTH
    length = round(max(1.0, min(length, total - start, 60.0)), 1)
    return round(start, 1), length


def auto_short(project_id, wait=wait_import, ai=False, automate=None):
    """Import -> highlight cut -> (Gemini Korean narration) -> approve -> render.

    Every failure leaves an editable project. With ai=True a Gemini failure stops the job
    instead of rendering a plain re-upload without the Korean commentary layer.
    """
    try:
        record = wait(project_id)
        if record.get('status') != 'imported':
            return job(project_id, 'error', (record.get('message') or '원본을 가져오지 못했어요.') +
                       ' 편집기에서 원본 파일을 직접 올릴 수 있어요.')
        job(project_id, 'running', '하이라이트 구간을 찾는 중이에요.')
        start, length = best_range(project_id)
        doc = production.project(project_id)['document']
        production.update_project({'id': project_id, 'settings': {**doc['settings'], 'start': start, 'duration': length},
                                   'clips': [{'start': start, 'end': round(start + length, 1)}]})
        if ai:
            job(project_id, 'running', 'Gemini가 영상을 보고 한국어 해설과 음성을 만드는 중이에요.')
            if automate is None:
                import gemini_ai
                automate = gemini_ai.automate
            automate(project_id)
        production.approve(project_id)
        job(project_id, 'running', f'{start:g}초부터 {length:g}초 구간으로 영상을 만드는 중이에요.')
        result = production.start_render(project_id)
        if result.get('status') == 'completed':
            job(project_id, 'done', '쇼츠가 완성됐어요.')
    except ValueError as exc:
        job(project_id, 'error', str(exc) + ' 편집기에서 이어서 만들 수 있어요.')
    except Exception:
        traceback.print_exc()
        job(project_id, 'error', '자동 생성 중 오류가 났어요. 편집기에서 이어서 만들 수 있어요.')


def sync_render_status():
    """Close running jobs whose render finished or failed (the render worker runs separately)."""
    with CONNECT() as con:
        running = [row['project_id'] for row in con.execute(
            "SELECT project_id FROM cc_jobs WHERE status='running' AND message LIKE '%영상을 만드는 중%'")]
    for project_id in running:
        try:
            status = production.project(project_id)['status']
        except ValueError:
            job(project_id, 'error', '프로젝트가 삭제됐어요.')
            continue
        if status == 'completed':
            job(project_id, 'done', '쇼츠가 완성됐어요.')
        elif status == 'error':
            job(project_id, 'error', '렌더링에 실패했어요. 편집기에서 메시지를 확인하세요.')


def recover():
    """Auto jobs cannot survive a server restart; leave the project for manual editing."""
    with CONNECT() as con:
        con.execute("""UPDATE cc_jobs SET status='error',message='서버 재시작으로 자동 생성이 멈췄어요. 편집기에서 이어서 만들 수 있어요.'
                       WHERE status IN ('queued','running') AND message NOT LIKE '%영상을 만드는 중%'""")
