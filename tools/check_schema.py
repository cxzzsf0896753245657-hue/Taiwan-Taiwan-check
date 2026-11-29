"""檢查所有資料檔與 index.html 是否符合 site/data/schema.json。

用法：python3 tools/check_schema.py      （有錯誤時結束碼 1，GitHub Actions 會標紅）
檢查內容：
  - entries.json / ext.json：必填欄位、category / tag / status / party / 來源 kind 是否為規格內的值、日期格式
  - brands.json / brands_auto.json：鍵是否對得到條目、kind 是否在 holding_kinds、來源格式
  - inbox.json：事件與 holdings 欄位
  - index.html：CATS、TAGS、PARTIES、ST 的值與標籤是否和規格一致（規格改了但網頁沒跟上會在這裡抓到）
"""
import json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spec import SCHEMA, CATS, TAGS, STATUS, PARTIES, SOURCE_KINDS, HOLDING_KINDS, ROOT  # noqa: E402

DATA = os.path.join(ROOT, 'site', 'data')
DATE = re.compile(r'^\d{4}(-\d{2}(-\d{2})?)?$')
errs, warns = [], []


def load(n, d):
    p = os.path.join(DATA, n)
    return json.load(open(p, encoding='utf-8')) if os.path.exists(p) else d


def chk_src(where, s):
    if not isinstance(s, dict) or not s.get('pub'):
        errs.append(f'{where}: 來源缺 pub')
        return
    if s.get('kind') not in SOURCE_KINDS:
        errs.append(f'{where}: 來源 kind 不合法 {s.get("kind")}')
    if s.get('url') and not str(s['url']).startswith('http'):
        errs.append(f'{where}: 來源網址格式錯誤')


def chk_event(where, v):
    if v.get('tag') not in TAGS:
        errs.append(f'{where}: tag 不合法 {v.get("tag")}')
    if v.get('status') not in STATUS:
        errs.append(f'{where}: status 不合法 {v.get("status")}')
    if not v.get('date'):
        warns.append(f'{where}: 日期未詳')
    elif not DATE.match(str(v['date'])):
        errs.append(f'{where}: 日期格式錯誤 {v.get("date")}')
    if v.get('party') and v['party'] not in PARTIES:
        errs.append(f'{where}: party 不合法 {v["party"]}')
    if not v.get('text'):
        errs.append(f'{where}: 缺 text')
    if not v.get('sources'):
        warns.append(f'{where}: 沒有來源')
    for s in v.get('sources') or []:
        chk_src(where, s)
    if v.get('images'):
        errs.append(f'{where}: 公開資料不可含截圖 images（只能放私人區）')


def chk_entries(fname):
    ids = set()
    for e in load(fname, []):
        w = f'{fname}:{e.get("id")}'
        for k in ('id', 'name', 'category', 'events'):
            if not e.get(k):
                errs.append(f'{w}: 缺 {k}')
        if e.get('id') in ids:
            errs.append(f'{w}: id 重複')
        ids.add(e.get('id'))
        if e.get('category') not in CATS:
            errs.append(f'{w}: category 不合法 {e.get("category")}')
        if e.get('party') and e['party'] not in PARTIES:
            errs.append(f'{w}: party 不合法 {e["party"]}')
        for i, v in enumerate(e.get('events') or []):
            chk_event(f'{w}#{i}', v)
    return ids


def chk_holdings(fname, ids):
    for k, lst in load(fname, {}).items():
        if k not in ids:
            warns.append(f'{fname}: {k} 對不到任何條目')
        for b in lst:
            w = f'{fname}:{k}:{b.get("name")}'
            if not b.get('name'):
                errs.append(f'{w}: 缺 name')
            if b.get('kind') not in HOLDING_KINDS:
                errs.append(f'{w}: kind 不合法 {b.get("kind")}（可用：{"、".join(HOLDING_KINDS)}）')
            if b.get('src'):
                chk_src(w, b['src'])


def chk_index():
    s = open(os.path.join(ROOT, 'site', 'index.html'), encoding='utf-8').read()

    def arr(name):
        m = re.search(r'const ' + name + r'=\[(.*?)\];', s)
        return re.findall(r'"([^"]+)"', m.group(1)) if m else None
    for name, want in (('CATS', CATS), ('TAGS', TAGS), ('PARTIES', PARTIES)):
        got = arr(name)
        if got != want:
            errs.append(f'index.html: {name} 與規格不同（網頁 {got}，規格 {want}）')
    m = re.search(r'const ST=\{(.*?)\};', s)
    got = dict(re.findall(r'(\w+):\["([^"]+)"', m.group(1))) if m else {}
    for st in SCHEMA['statuses']:
        if got.get(st['code']) != st['label']:
            errs.append(f'index.html: 狀態 {st["code"]} 標籤為 {got.get(st["code"])}，規格為 {st["label"]}')


ids = chk_entries('entries.json') | chk_entries('ext.json')
chk_holdings('brands.json', ids)
chk_holdings('brands_auto.json', ids)
for it in load('inbox.json', {'items': []}).get('items', []):
    w = f'inbox:{it.get("id")}'
    if it.get('category') and it['category'] not in CATS:
        errs.append(f'{w}: category 不合法')
    if it.get('event'):
        chk_event(w, it['event'])
    for h in it.get('holdings') or []:
        if h.get('kind') not in HOLDING_KINDS:
            errs.append(f'{w}: holdings kind 不合法 {h.get("kind")}')
chk_index()

for w in warns[:30]:
    print('注意', w)
for e in errs[:80]:
    print('錯誤', e)
print(f'規格 v{SCHEMA["version"]}：錯誤 {len(errs)}，注意 {len(warns)}')
sys.exit(1 if errs else 0)
