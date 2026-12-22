"""把自動收集（site/data/inbox.json）整理進正式紀錄。每日流程會呼叫，每週實際整理一次；也可手動跑。

  python3 tools/promote_inbox.py            整理並寫檔
  python3 tools/promote_inbox.py --dry      只列出會怎麼做，不寫檔
  python3 tools/promote_inbox.py --weekly   距離上次整理不到 6 天就略過（每日流程用這個，等於每週整理一次）

規則：
  1. 來源夠強（政府／法院文件，或兩家以上不同媒體；同集團子網域算同一家）→ 轉成 entries.json 的正式紀錄。
     同一對象、同一案件、同一狀態且相差 10 天內的連續報導併成一筆（留最新說明，來源合併）；
     正式紀錄已有同議題、同狀態且相差 3 天內的事件 → 只補來源，不新增。
  2. 只有一家媒體 → 繼續顯示「待查證」；超過 30 天仍沒有第二個來源 → 不再顯示。
     不顯示的只是標成 rejected，資料保留在 inbox.json，之後也不會重複收進來。
  3. 修改既有紀錄前，原內容先寫進 history.json。
"""
import copy, datetime, hashlib, json, os, sys, urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import process_inbox as P  # noqa: E402

KEEP_DAYS, SAME_CASE_DAYS, SAME_EVENT_DAYS = 30, 10, 3


def outlet(url):
    p = (urllib.parse.urlparse(url).hostname or '').split('.')
    return '.'.join(p[-3:] if len(p) >= 3 and p[-2] in ('com', 'gov', 'org', 'net', 'edu') and len(p[-1]) == 2 else p[-2:])


def strong(ev):
    src = [s for s in ev.get('sources', []) if s.get('url')]
    return any(s.get('kind') in ('gov', 'court') for s in src) or len({outlet(s['url']) for s in src}) >= 2


def day(d):
    try:
        return datetime.date.fromisoformat(str(d))
    except ValueError:
        return None


def near(a, b, n):
    a, b = day(a), day(b)
    return bool(a and b) and abs((a - b).days) <= n


def add_sources(ev, more):
    have = {s.get('url') for s in ev['sources']}
    new = [s for s in more if s.get('url') not in have]
    ev['sources'] += new
    return len(new)


def main(dry, weekly=False):
    meta = P.load('meta.json', {})
    if weekly and near(meta.get('lastTidy', '')[:10], P.NOW[:10], 5):
        print('本週已整理過')
        return
    entries, ext = P.load('entries.json', []), P.load('ext.json', [])
    inbox, hist, auto = P.load('inbox.json', {'items': []}), P.load('history.json', []), P.load('brands_auto.json', {})
    find = {P.norm(n): e for L in (ext, entries) for e in L for n in [e['name']] + e.get('aliases', [])}
    before, done, out = {}, set(), []
    today = datetime.datetime.now(datetime.timezone.utc)
    ready = []
    for it in inbox['items']:
        if it.get('stage') == 'rejected':
            continue
        if strong(it['event']):
            ready.append(it)
        elif (today - datetime.datetime.fromisoformat(it['created'].replace('Z', '+00:00'))).days > KEEP_DAYS:
            it.update(stage='rejected', note=f'超過 {KEEP_DAYS} 天仍只有一家媒體')
            out.append(f"下架 {it['name']}")
    ready.sort(key=lambda i: str(i['event']['date']))
    groups = []
    for it in ready:   # 連續報導併案
        g = next((g for g in groups if P.norm(g['name']) == P.norm(it['name']) and g['event'].get('case') and
                  P.norm(g['event']['case']) == P.norm(it['event'].get('case')) and g['event']['status'] == it['event']['status']
                  and near(g['event']['date'], it['event']['date'], SAME_CASE_DAYS)), None)
        if g:
            old = g['event']
            g['event'] = copy.deepcopy(it['event'])
            add_sources(g['event'], old['sources'])
            g['aliases'] = list(dict.fromkeys(g['aliases'] + it.get('aliases', [])))
            out.append(f"併案 {it['name']} {it['event']['date']}")
        else:
            groups.append({**copy.deepcopy(it)})
        done.add(id(it))
    for g in groups:
        ev = g['event']
        ev.pop('inbox', None)
        ev.pop('manual', None)
        e = find.get(P.norm(g['name']))
        if not e:
            e = {'id': 'a-' + hashlib.sha1(P.norm(g['name']).encode()).hexdigest()[:8], 'name': g['name'], 'aliases': g.get('aliases', []),
                 'category': g['category'], 'tags': [], 'related': g.get('related', []), 'summary': g.get('summary', ''),
                 'origin': 'auto', 'updated': P.NOW, 'events': []}
            if ev.get('party'):
                e['party'] = ev['party']
            entries.append(e)
            for n in [e['name']] + e['aliases']:
                find.setdefault(P.norm(n), e)
            out.append(f"新增 {e['name']}")
        else:
            before.setdefault(e['id'], (e, copy.deepcopy(e), []))
            before[e['id']][2].extend(s['url'] for s in ev['sources'] if s.get('url'))
            if e in ext:   # 有新事件的外部彙整對象移到正式紀錄，之後才會被追蹤
                ext.remove(e)
                entries.append(e)
        same = next((v for v in e['events'] if v.get('tag') == ev['tag'] and v.get('status') == ev['status']
                     and near(v.get('date'), ev['date'], SAME_EVENT_DAYS)), None)
        if same:
            add_sources(same, ev['sources'])
            out.append(f"補來源 {e['name']} {same['date']}")
        else:
            e['events'].append(ev)
            out.append(f"加事件 {e['name']} {ev['date']} {ev['status']}")
        e['events'].sort(key=lambda v: str(v.get('date') or ''))
        e['tags'] = list(dict.fromkeys(e.get('tags', []) + [v['tag'] for v in e['events']]))
        e['updated'] = P.NOW
        if g.get('holdings'):
            have = {P.norm(h['name']) for h in P.load('brands.json', {}).get(e['id'], []) + auto.get(e['id'], [])}
            auto.setdefault(e['id'], []).extend(h for h in g['holdings'] if P.norm(h['name']) not in have)
    for e, old, src in before.values():
        eid = old.pop('id')
        hist.append({'entryId': eid, 'name': e['name'], 'at': P.NOW, 'reason': '自動收集的事件整理併入', 'by': '定期整理', 'before': old, 'source': src})
    inbox['items'] = [i for i in inbox['items'] if id(i) not in done]
    print('\n'.join(out) or '沒有需要整理的')
    print(f'轉正 {len(done)} 筆；剩餘待查證 {sum(i.get("stage") != "rejected" for i in inbox["items"])} 筆')
    if dry:
        return
    meta['lastTidy'] = P.NOW
    P.save('meta.json', meta)
    if not out:
        return
    P.save('entries.json', entries)
    with open(os.path.join(P.DATA, 'ext.json'), 'w', encoding='utf-8') as f:
        json.dump(ext, f, ensure_ascii=False)
    P.save('history.json', hist)
    P.save('brands_auto.json', auto)
    P.save('inbox.json', inbox)


if __name__ == '__main__':
    main('--dry' in sys.argv, '--weekly' in sys.argv)
