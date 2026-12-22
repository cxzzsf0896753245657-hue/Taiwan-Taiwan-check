"""每日自動更新（Gemini 免費額度）。

流程：
 1. 依 tools/weekly_topics.json 的每個主題找最近 N 天的新事件：
    - 有 Google 搜尋（付費方案）：Gemini 自己搜尋。
    - 免費方案（Gemini 3 以後不提供搜尋）：程式自動改用「新聞模式」，先抓主流媒體 RSS 與 Bing 新聞全文，
      Gemini 只讀這些文章判斷。第一次呼叫被拒（429）就自動切換，不用設定。
 2. 追蹤既有「起訴／審理中／有罪未確定／調查中」案件的最新進度（每天輪流檢查一批）。
 3. 程式逐筆檢查 Gemini 的回答（欄位、列舉值、日期、字數），並實際打開每個來源網址，
    確認網址讀得到、頁面有提到對象，才採用。查不到來源的一律丟棄，並寫進 weekly_log.json。
 4. 採用的事件寫進 site/data/inbox.json（stage "ai"、origin "weekly"），網站會合併顯示；
    來源不夠強（沒有官方文件、也不到兩家媒體）的標示為「待查證」。每個主題做完就存檔。
    不會修改 entries.json，所以原始資料不會被 AI 改壞。
模型：自動挑目前可用的最新 Gemini Flash；額度用完或忙線會換下一個模型。
指令：本檔案讀取 tools/weekly_prompt.md 作為完整指令，可直接在 GitHub 網頁上編輯。
規格：欄位、列舉值、名下事業（holdings）格式都由 site/data/schema.json 決定（經 tools/spec.py），改規格不用改程式。
名下事業：新事件附帶的 holdings 寫進 inbox；有搜尋功能時另輪流替既有公司補名下事業，寫進 site/data/brands_auto.json
  （新聞模式沒有搜尋，這段會略過）。
環境變數：GEMINI_API_KEY（必要）、GEMINI_MODEL、WEEKLY_DAYS（預設 10，workflow 設 3）、WEEKLY_TRACK（預設 10）、
  WEEKLY_HOLD（預設 6）、WEEKLY_SLEEP（預設 13 秒）、WEEKLY_DRY=1（只印不寫）。
"""
import datetime, html, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import process_inbox as P  # noqa: E402
import spec as SPEC  # noqa: E402  規格來自 site/data/schema.json

TOOLS = os.path.dirname(os.path.abspath(__file__))
TZ = datetime.timezone(datetime.timedelta(hours=8))
TODAY = datetime.datetime.now(TZ).date()
POLITICAL = SPEC.POLITICAL
COMPANY_CATS = ('企業/品牌', '食品/產品', 'App/科技', '企業人物')
MAX_NEW = 40
SLEEP = float(os.environ.get('WEEKLY_SLEEP', '13'))   # 免費額度每分鐘次數有限


class RateLimited(Exception):
    pass


FALLBACK = []   # 目前模型沒有免費額度（429 limit 0）時依序改用
MODEL = {}


def pick_model(key, want=None):
    """用 ListModels 找目前可用、支援 generateContent 的最新 Flash 模型（舊模型下架時自動換新）。"""
    try:
        names, tok = [], ''
        for _ in range(5):
            u = 'https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key=' + urllib.parse.quote(key) + (('&pageToken=' + tok) if tok else '')
            d = json.load(urllib.request.urlopen(u, timeout=30))
            names += [m['name'].split('/')[-1] for m in d.get('models', []) if 'generateContent' in m.get('supportedGenerationMethods', [])]
            tok = d.get('nextPageToken')
            if not tok:
                break
    except Exception as ex:
        print('list models failed', str(ex)[:120])
        return want or 'gemini-3.5-flash'
    if want and want in names:
        return want
    def ver(n):
        m = re.match(r'gemini-(\d+(?:\.\d+)?)-flash$', n)
        return float(m.group(1)) if m else -1
    flash = sorted((n for n in names if ver(n) > 0), key=ver, reverse=True)
    lite = sorted((n for n in names if re.match(r'gemini-[\d.]+-flash-lite$', n)), reverse=True)
    FALLBACK[:] = [n for n in flash[1:] + lite]
    if flash:
        return flash[0]
    alt = [n for n in names if n.startswith('gemini-') and 'flash' in n and not re.search(r'image|tts|live|audio|embed|lite', n)]
    return (alt or [want or 'gemini-3.5-flash'])[0]


class NoGrounding(Exception):
    pass


def ask(prompt, key, model):
    grounded = MODEL.get('mode', 'search') == 'search'
    body = {'contents': [{'role': 'user', 'parts': [{'text': prompt}]}], 'generationConfig': {'temperature': 0.1}}
    if grounded:
        body['tools'] = [{'google_search': {}}]
    model = MODEL.get('use', model)
    waited = False
    for attempt in range(10):
        url = f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}'
        try:
            req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'content-type': 'application/json'})
            r = json.loads(urllib.request.urlopen(req, timeout=180).read())
            MODEL['ok'] = True
            break
        except urllib.error.HTTPError as e:
            if e.code in (429, 404):
                msg = e.read().decode('utf-8', 'ignore')
                print(f'{e.code} from {model}:', re.sub(r'\s+', ' ', msg)[:1200])
                # 404、明確額度為 0、或這個模型一次都還沒成功就 429 → 視為此模型不可用，換下一個
                zero = e.code == 404 or re.search(r'limit: 0\b|"quotaValue": "0"', msg) or not MODEL.get('ok')
                if e.code == 429 and grounded and not MODEL.get('ok'):
                    # 免費方案的 Gemini 3 以後不提供 Google 搜尋；改用「自己抓新聞、Gemini 只讀文章」模式
                    raise NoGrounding()
                if zero and FALLBACK:
                    model = MODEL['use'] = FALLBACK.pop(0)
                    print('switch model ->', model)
                    continue
                d = re.search(r'"retryDelay": "(\d+)s"', msg)
                if e.code == 429 and not waited:
                    waited = True   # 每分鐘次數上限：等一下再試
                    time.sleep(min(int(d.group(1)) if d else 60, 90) + 2)
                    continue
                if e.code == 429 and FALLBACK:
                    model = MODEL['use'] = FALLBACK.pop(0)   # 每日額度用完：換另一個模型（額度分開計算）
                    print('switch model ->', model)
                    waited = False
                    continue
                raise RateLimited()
            if e.code >= 500:
                # Gemini 忙線（503）常見：逐步拉長等待再試；仍失敗就換備用模型
                if attempt < 4:
                    time.sleep(15 * (attempt + 1))
                    continue
                if FALLBACK:
                    model = MODEL['use'] = FALLBACK.pop(0)
                    print('switch model (5xx) ->', model)
                    continue
            raise
        except (TimeoutError, urllib.error.URLError) as e:
            # 讀取逾時或連線中斷：等一下再試
            if attempt < 3:
                print('retry after', str(e)[:80])
                time.sleep(15 * (attempt + 1))
                continue
            raise
    cand = (r.get('candidates') or [{}])[0]
    txt = ''.join(p.get('text', '') for p in (cand.get('content') or {}).get('parts', []))
    txt = re.sub(r'^```(?:json)?|```$', '', txt.strip(), flags=re.M).strip()
    m = re.search(r'\{[\s\S]*\}', txt)
    if not m:
        raise ValueError('回答裡沒有 JSON')
    return json.loads(m.group(0))


def probe(url):
    """打開來源網址：回傳 (最終網址, 標題+摘要+內文) 或 None。"""
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (bilei-weekly)'})
        resp = urllib.request.urlopen(req, timeout=25)
        final = resp.geturl()
        raw = resp.read(1_500_000).decode('utf-8', 'ignore')
    except Exception:
        return None
    title = re.search(r'<title[^>]*>(.*?)</title>', raw, re.S | re.I)
    body = re.sub(r'<script[\s\S]*?</script>|<style[\s\S]*?</style>', ' ', raw)
    text = re.sub(r'<[^>]+>', ' ', body)
    return final, ((title.group(1) if title else '') + ' ' + text)[:200000]


# ---- 新聞模式（不需要 Gemini 的 Google 搜尋，免費方案可用）----
FEEDS = [  # 主流媒體 RSS：直接網址，近幾天的新聞
    'https://feeds.feedburner.com/rsscna/social', 'https://feeds.feedburner.com/rsscna/politics',
    'https://feeds.feedburner.com/rsscna/local', 'https://feeds.feedburner.com/rsscna/finance',
    'https://feeds.feedburner.com/rsscna/lifehealth', 'https://feeds.feedburner.com/rsscna/stars',
    'https://news.ltn.com.tw/rss/society.xml', 'https://news.ltn.com.tw/rss/politics.xml',
    'https://news.ltn.com.tw/rss/life.xml', 'https://news.ltn.com.tw/rss/business.xml',
    'https://news.pts.org.tw/xml/newsfeed.xml',
]
NEWS_HOSTS = ('cna.com.tw', 'ltn.com.tw', 'pts.org.tw', 'udn.com', 'chinatimes.com', 'tvbs.com.tw', 'mirrormedia.mg',
              'storm.mg', 'ettoday.net', 'setn.com', 'nownews.com', 'ftvnews.com.tw', 'cts.com.tw', 'ttv.com.tw',
              'yahoo.com', 'rti.org.tw', 'businesstoday.com.tw', 'cw.com.tw', 'twreporter.org', 'judicial.gov.tw', 'gov.tw')
_FEED_CACHE = {}


def _get(url, n=2_000_000):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (bilei-daily)', 'Accept-Language': 'zh-TW'})
    return urllib.request.urlopen(req, timeout=25).read(n).decode('utf-8', 'ignore')


def _rss_items(xml):
    out = []
    for it in re.findall(r'<item[\s>][\s\S]*?</item>', xml):
        g = lambda tag: (re.search(rf'<{tag}[^>]*>([\s\S]*?)</{tag}>', it) or [None, ''])[1]
        clean = lambda x: re.sub(r'<[^>]+>', ' ', re.sub(r'<!\[CDATA\[|\]\]>', '', x or '')).strip()
        link = html.unescape(clean(g('link')))
        m = re.search(r'[?&]url=([^&]+)', link)   # Bing 轉址
        if m and 'bing.com' in link:
            link = urllib.parse.unquote(m.group(1))
        d = clean(g('pubDate'))
        try:
            dt = datetime.datetime.strptime(d[:25].strip(), '%a, %d %b %Y %H:%M:%S').date()
        except Exception:
            dt = None
        out.append({'title': clean(g('title')), 'url': link, 'date': dt, 'desc': clean(g('description'))[:300],
                    'pub': clean(g('News:Source') or g('source'))})
    return out


def feed(url):
    if url not in _FEED_CACHE:
        try:
            _FEED_CACHE[url] = _rss_items(_get(url))
        except Exception as ex:
            print('feed failed', url[:80], str(ex)[:80])
            _FEED_CACHE[url] = []
    return _FEED_CACHE[url]


def bing_news(q):
    return feed('https://www.bing.com/news/search?format=rss&setlang=zh-hant&cc=tw&q=' + urllib.parse.quote(q))


def news_context(queries, keywords, since, maxn=10, must=None):
    """找近期新聞並抓全文，給 Gemini 讀。must：標題或摘要必須包含的字（追蹤特定對象時用）。"""
    pool = []
    for q in queries:
        pool += bing_news(q)
    nb = len(pool)
    for f in FEEDS:
        pool += [x for x in feed(f) if any(k in x['title'] + x['desc'] for k in keywords)]
    print(f'  pool: bing {nb}, feeds {len(pool) - nb}', (pool[0]['url'][:90] + ' ' + str(pool[0]['date'])) if pool else '')
    seen, picked = set(), []
    for x in pool:
        u = x['url']
        if not u.startswith('http') or u in seen or (x['date'] and x['date'].isoformat() < since):
            continue
        if not any(h in urllib.parse.urlparse(u).netloc for h in NEWS_HOSTS):
            continue
        if must and not any(m in x['title'] + x['desc'] for m in must):
            continue
        seen.add(u)
        picked.append(x)
    out = []
    for x in picked[:maxn * 2]:
        got = probe(x['url'])
        if not got:
            continue
        text = re.sub(r'\s+', ' ', got[1])
        i = text.find(x['title'][:8]) if x['title'] else -1
        out.append(f"[{len(out) + 1}] {x['title']}｜{x['pub'] or urllib.parse.urlparse(got[0]).netloc}｜{x['date'] or ''}\n網址：{got[0]}\n內文：{text[max(i, 0):max(i, 0) + 2500]}")
        if len(out) >= maxn:
            break
    return out


def news_block(arts):
    return ('\n\n## 本次沒有搜尋工具：只能根據下列新聞判斷\n'
            '以下是程式替你抓好的近期新聞全文。只能根據這些文章寫事件，不可用記憶補充；'
            'sources 的 url 必須逐字使用下列「網址」，pub 寫媒體名稱，kind 寫 news（政府或法院網站寫 gov／court）。'
            '同一事件有兩家以上媒體時都列出；只有一家媒體報導也可以收（程式會自動標成待查證），不要因為只有一家就放棄。'
            '文章不符合收錄標準就不要收，沒有就輸出空清單。\n\n' + '\n\n'.join(arts))


def mentions(key, page):
    """頁面是否真的提到 key（兩者都已 norm）。兩個字的名字若每次出現後面都接同一個字，
    就是另一個更長的名字（例：立委「黃仁」與「黃仁勳」），不算提到。"""
    if not key:
        return False
    if not re.fullmatch(r'[\u4e00-\u9fff]{2}', key):
        return key in page
    nxt = [page[m.end():m.end() + 1] for m in re.finditer(re.escape(key), page)]
    return bool(nxt) and not (len(nxt) >= 3 and len(set(nxt)) == 1 and re.match(r'[\u4e00-\u9fff]', nxt[0]))


def canon_names():
    """所有已知名稱 -> 正式名稱（含別名），用正規化字串比對。"""
    m = {}
    for n, c in P.known_names():
        m.setdefault(P.norm(n), c)
    for it in P.load('inbox.json', {'items': []})['items']:
        m.setdefault(P.norm(it['name']), it['name'])
    return m


def existing_index():
    urls, keys = set(), set()
    for f in ('entries.json', 'ext.json'):
        for e in P.load(f, []):
            for ev in e.get('events', []):
                urls |= {s.get('url') for s in ev.get('sources', []) if s.get('url')}
                keys.add((P.norm(e['name']), ev.get('date'), ev.get('tag'), ev.get('status')))
    for it in P.load('inbox.json', {'items': []})['items']:
        ev = it['event']
        urls |= {s.get('url') for s in ev.get('sources', []) if s.get('url')}
        keys.add((P.norm(it['name']), ev.get('date'), ev.get('tag'), ev.get('status')))
    return urls, keys


def validate(c, canon, forced_name=None):
    """檢查一筆 Gemini 事件。回傳 (item 或 None, 原因)。"""
    if not isinstance(c, dict):
        return None, '格式不是物件'
    name = str(c.get('name') or '').strip()
    if forced_name:
        name = forced_name
    if not (1 <= len(name) <= 40):
        return None, '名稱缺漏或過長'
    name = canon.get(P.norm(name), name)
    cat, tag, st = c.get('category'), c.get('tag'), c.get('status')
    if cat not in P.CATS:
        return None, f'category 不合法：{cat}'
    if tag not in P.TAGS:
        return None, f'tag 不合法：{tag}'
    if st not in P.STATUS:
        return None, f'status 不合法：{st}'
    d = str(c.get('date') or '')
    if not re.fullmatch(r'\d{4}(-\d{2}(-\d{2})?)?', d):
        return None, f'日期格式不合法：{d}'
    try:
        if datetime.date.fromisoformat((d + '-01-01')[:10] if len(d) == 4 else (d + '-01')[:10] if len(d) == 7 else d) > TODAY:
            return None, '日期在未來'
    except ValueError:
        return None, f'日期不存在：{d}'
    text = re.sub(r'\s+', ' ', str(c.get('text') or '')).strip()
    if not (10 <= len(text) <= 400):
        return None, '事件說明長度不合'
    if not isinstance(c.get('sources'), list) or not c['sources']:
        return None, '沒有來源'
    # 追蹤既有對象時不採用 AI 新給的別名，避免把別人的新聞掛上來
    keys = {P.norm(name)} | {P.norm(a) for a in ([] if forced_name else c.get('aliases') or []) if isinstance(a, str) and len(a) >= 2}
    keys |= {P.norm(a) for a, cn in P.known_names() if cn == name and len(a) >= 2}
    verified, seen = [], set()
    for s in c['sources'][:5]:
        u = str((s or {}).get('url') or '')
        if not u.startswith('https://') or u in seen:
            continue
        seen.add(u)
        got = probe(u)
        if not got:
            continue
        final, page = got
        if urllib.parse.urlparse(final).hostname and 'google' in urllib.parse.urlparse(final).hostname:
            continue        # 還在搜尋轉址頁，不算數
        np = P.norm(page)
        if not any(mentions(k, np) for k in keys):
            continue        # 網頁沒有提到對象
        verified.append({'pub': str(s.get('pub') or urllib.parse.urlparse(final).hostname)[:40],
                         't': str(s.get('t') or '')[:100], 'url': final, 'kind': P.kind_of(final)})
    if not verified:
        return None, '來源網址讀不到或沒提到對象'
    official = any(v['kind'] in ('gov', 'court') for v in verified)
    hosts = {urllib.parse.urlparse(v['url']).hostname for v in verified if v['kind'] == 'news'}
    strong = official or len(hosts) >= 2
    if tag in ('性犯罪', '性騷擾') and (not strong or st in ('report', 'invest')):
        return None, '性犯罪／性騷擾需官方文件或兩家媒體，且不收單純指控'
    if st == 'final' and not official:
        st = 'guilty'
    ev = {'date': d, 'tag': tag, 'status': st, 'text': text, 'sources': verified, 'manual': not strong}
    if isinstance(c.get('case'), str) and c['case'].strip():
        ev['case'] = c['case'].strip()[:40]
    if cat in POLITICAL and c.get('party') in P.PARTIES:
        ev['party'] = c['party']
    aliases = [a for a in (c.get('aliases') or []) if isinstance(a, str) and 2 <= len(a) <= 30][:5]
    related = [a for a in (c.get('related') or []) if isinstance(a, str) and 1 <= len(a) <= 40][:6]
    item = {'name': name, 'aliases': aliases, 'category': cat, 'related': related, 'summary': text[:80],
            'verified': strong, 'event': ev}
    if cat in COMPANY_CATS and c.get('holdings'):
        hs = check_holdings(c.get('holdings'), keys)
        if hs:
            item['holdings'] = hs
    return item, 'ok'


def check_holdings(raw, owner_keys):
    """驗證名下事業：kind 合法、來源網址讀得到且頁面提到該事業名稱。回傳清單。"""
    out, seen = [], set()
    for h in (raw or [])[:40]:
        if not isinstance(h, dict):
            continue
        n = str(h.get('name') or '').strip()
        k = h.get('kind')
        if not (1 <= len(n) <= 40) or k not in SPEC.HOLDING_KINDS or P.norm(n) in seen:
            continue
        src = h.get('src') or {}
        u = str(src.get('url') or '')
        if not u.startswith('https://'):
            continue
        got = probe(u)
        if not got:
            continue
        final, page = got
        np = P.norm(page)
        if P.norm(n) not in np:
            continue            # 來源頁面沒提到這個事業
        seen.add(P.norm(n))
        kind = P.kind_of(final)
        out.append({'name': n, 'kind': k, 'note': str(h.get('note') or '')[:120],
                    'src': {'pub': str(src.get('pub') or urllib.parse.urlparse(final).hostname)[:40], 't': str(src.get('t') or '')[:100], 'url': final, 'kind': kind},
                    'manual': kind == 'news'})
    return out


def holding_targets(limit, checked):
    """還沒有（或很少）名下事業的公司類對象，依上次檢查時間輪流。"""
    brands = P.load('brands.json', {})
    auto = P.load('brands_auto.json', {})
    cands = []
    for e in P.load('entries.json', []):
        if e.get('category') not in COMPANY_CATS:
            continue
        n = len(brands.get(e['id'], [])) + len(auto.get(e['id'], []))
        if n >= 15:
            continue
        cands.append((checked.get('hold:' + e['id'], ''), n, e))
    cands.sort(key=lambda x: (x[0], x[1]))
    return [c[2] for c in cands[:limit]]


def track_targets(limit, checked):
    cands = []
    for e in P.load('entries.json', []):
        evs = [v for v in e.get('events', []) if not v.get('retracted')]
        if not evs:
            continue
        last = max(evs, key=lambda v: v.get('date', ''))
        if last.get('status') in ('trial', 'guilty', 'invest', 'warn'):
            cands.append((checked.get(e['name'], ''), e, last))
    cands.sort(key=lambda x: x[0])
    return cands[:limit]


def main():
    key = os.environ.get('GEMINI_API_KEY', '')
    if not key:
        print('skipped: GEMINI_API_KEY not set')
        return
    model = pick_model(key, os.environ.get('GEMINI_MODEL') or None)
    print('model:', model, '| fallback:', ', '.join(FALLBACK[:6]))
    days = int(os.environ.get('WEEKLY_DAYS', '10'))
    dry = os.environ.get('WEEKLY_DRY') == '1'
    template = open(os.path.join(TOOLS, 'weekly_prompt.md'), encoding='utf-8').read()
    topics = json.load(open(os.path.join(TOOLS, 'weekly_topics.json'), encoding='utf-8'))
    inbox = P.load('inbox.json', {'items': []})
    log = P.load('weekly_log.json', {'runs': [], 'checked': {}})
    canon = canon_names()
    urls, keys = existing_index()
    names = '、'.join(sorted({c for c in canon.values()}))
    since = (TODAY - datetime.timedelta(days=days)).isoformat()
    run = {'at': P.NOW, 'model': model, 'topics': [], 'accepted': [], 'rejected': [], 'tracked': []}
    n_new = 0
    # 同一天重跑時接續編號，避免兩筆不同事件共用同一個 id
    seq = max([int(m.group(1)) for it in inbox['items'] if (m := re.fullmatch(rf'wk-{TODAY:%Y%m%d}-(\d+)', str(it.get('id'))))] or [0])

    def prompt_for(task, since_d, context=''):
        return (template.replace('{{TODAY}}', TODAY.isoformat()).replace('{{SINCE}}', since_d)
                .replace('{{TASK}}', task).replace('{{SPEC}}', SPEC.prompt_spec()).replace('{{NAMES}}', names).replace('{{CONTEXT}}', context))

    def run_ask(task, since_d, ctx='', queries=(), keywords=(), must=None):
        """有搜尋工具就直接問；免費方案沒有搜尋工具時，先自己抓新聞再交給 Gemini 讀。"""
        if MODEL.get('mode') == 'news':
            arts = news_context(queries, keywords, since_d, must=must)
            print(f'  news: {len(arts)} articles', ' / '.join(a.split('\n')[0][:40] for a in arts[:4]))
            if not arts:
                return {}
            res = ask(prompt_for(task, since_d, ctx + news_block(arts)), key, model)
            if not (isinstance(res, dict) and res.get('events')):
                print('  gemini:', json.dumps(res, ensure_ascii=False)[:200])
            return res
        try:
            return ask(prompt_for(task, since_d, ctx), key, model)
        except NoGrounding:
            print('Google 搜尋需要付費方案 → 改用新聞模式（自己抓新聞，Gemini 只讀文章）')
            MODEL.update(mode='news', use=model, ok=False)
            run['mode'] = 'news'
            return run_ask(task, since_d, ctx, queries, keywords, must)

    def take(cands, label, forced=None):
        nonlocal n_new, seq
        got = 0
        for c in cands:
            if n_new >= MAX_NEW:
                break
            item, why = validate(c, canon, forced)
            nm = (c.get('name') if isinstance(c, dict) else '') or '?'
            if not item:
                run['rejected'].append({'topic': label, 'name': nm, 'reason': why})
                continue
            ev = item['event']
            srcurls = {s['url'] for s in ev['sources']}
            if srcurls & urls or (P.norm(item['name']), ev['date'], ev['tag'], ev['status']) in keys:
                run['rejected'].append({'topic': label, 'name': item['name'], 'reason': '重複（已有相同來源或事件）'})
                continue
            seq += 1
            item['id'] = f'wk-{TODAY:%Y%m%d}-{seq}'
            item.update({'created': P.NOW, 'stage': 'ai', 'origin': 'weekly'})
            ev['inbox'] = item['id']
            inbox['items'].append(item)
            urls.update(srcurls)
            keys.add((P.norm(item['name']), ev['date'], ev['tag'], ev['status']))
            canon.setdefault(P.norm(item['name']), item['name'])
            run['accepted'].append({'name': item['name'], 'tag': ev['tag'], 'status': ev['status'], 'verified': item['verified']})
            n_new += 1
            got += 1
        if got and not dry:   # 邊做邊存：中途被取消也不會白做
            inbox['updated'] = P.NOW
            P.save('inbox.json', inbox)
        return got

    try:
        for t in topics:
            try:
                res = run_ask(t['task'], since, queries=t.get('queries', []), keywords=t.get('keywords', []))
                cands = res.get('events') if isinstance(res, dict) else None
                cands = cands if isinstance(cands, list) else []
            except RateLimited:
                raise
            except Exception as e:
                run['topics'].append({'id': t['id'], 'error': str(e)[:100]})
                print('topic failed', t['id'], str(e)[:100])
                time.sleep(SLEEP)
                continue
            got = take(cands, t['label'])
            run['topics'].append({'id': t['id'], 'found': len(cands), 'accepted': got})
            print(f"{t['id']}: found {len(cands)}, accepted {got}")
            time.sleep(SLEEP)
        for _, e, last in track_targets(int(os.environ.get('WEEKLY_TRACK', '10')), log.get('checked', {})):
            ctx = '## 目前資料庫對此對象的紀錄（最新一筆）\n' + json.dumps({k: last.get(k) for k in ('date', 'case', 'tag', 'status', 'text')}, ensure_ascii=False)
            task = (f'追蹤既有案件的最新進度。對象是「{e["name"]}」，name 欄位必須寫「{e["name"]}」。'
                    f'資料庫目前最新一筆事件日期是 {last.get("date")}，狀態是 {last.get("status")}。'
                    '請只搜尋這個日期之後的新進展：新的起訴、判決（一審、二審、三審、更審、定讞）、處分、撤銷或不起訴。'
                    '新進展要輸出成一個新階段事件；沒有新進展就輸出 {"events": []}。')
            try:
                al = [e['name']] + [a for a in e.get('aliases', []) if len(a) >= 2]
                res = run_ask(task, max(last.get('date', since) or since, (TODAY - datetime.timedelta(days=60)).isoformat()), ctx,
                              queries=[e['name'] + ' 判決', e['name'] + ' 起訴'], keywords=al, must=al)
                cands = res.get('events') if isinstance(res, dict) and isinstance(res.get('events'), list) else []
            except RateLimited:
                raise
            except Exception as ex:
                print('track failed', e['name'], str(ex)[:100])
                time.sleep(SLEEP)
                continue
            log.setdefault('checked', {})[e['name']] = P.NOW
            got = take(cands, '追蹤：' + e['name'], forced=e['name'])
            run['tracked'].append({'name': e['name'], 'accepted': got})
            print(f"track {e['name']}: found {len(cands)}, accepted {got}")
            time.sleep(SLEEP)
        auto = P.load('brands_auto.json', {})
        run['holdings'] = []
        for e in ([] if MODEL.get('mode') == 'news' else holding_targets(int(os.environ.get('WEEKLY_HOLD', '6')), log.get('checked', {}))):
            have = [b['name'] for b in P.load('brands.json', {}).get(e['id'], []) + auto.get(e['id'], [])]
            task = (f'只整理「{e["name"]}」（{e["category"]}）的名下事業，不要找新事件。'
                    '輸出格式改為 {"holdings": [ … ]}，每筆格式見規格中的 holdings。'
                    + ('已收錄（不要重複）：' + '、'.join(have[:60]) + '。' if have else '')
                    + '找不到可靠來源就輸出 {"holdings": []}。')
            try:
                res = ask(prompt_for(task, since), key, model)
                raw = res.get('holdings') if isinstance(res, dict) else []
            except RateLimited:
                raise
            except Exception as ex:
                print('holdings failed', e['name'], str(ex)[:100])
                time.sleep(SLEEP)
                continue
            log.setdefault('checked', {})['hold:' + e['id']] = P.NOW
            hs = [h for h in check_holdings(raw, set()) if P.norm(h['name']) not in {P.norm(x) for x in have}]
            if hs:
                auto[e['id']] = auto.get(e['id'], []) + hs
            run['holdings'].append({'name': e['name'], 'added': len(hs)})
            print(f"holdings {e['name']}: +{len(hs)}")
            time.sleep(SLEEP)
        if not dry:
            P.save('brands_auto.json', auto)
    except RateLimited:
        run['note'] = '免費額度用完，明天（或手動再執行）繼續'
        print('rate limited; stopping early')

    run['rejected'] = run['rejected'][:60]
    print(f"accepted {len(run['accepted'])}, rejected {len(run['rejected'])}")
    if dry:
        print(json.dumps(run, ensure_ascii=False, indent=1))
        return
    inbox['updated'] = P.NOW
    P.save('inbox.json', inbox)
    log['runs'] = (log.get('runs', []) + [run])[-12:]
    P.save('weekly_log.json', log)
    meta = P.load('meta.json', {})
    meta.update({'lastAuto': P.NOW, 'note': f"每日自動更新：新增 {len(run['accepted'])} 筆（待查證 {sum(1 for a in run['accepted'] if not a['verified'])} 筆），追蹤 {len(run['tracked'])} 件既有案件"})
    P.save('meta.json', meta)


if __name__ == '__main__':
    main()
