"""讀取 site/data/schema.json（資料規格的唯一來源），提供列舉值與給 Gemini 的格式說明。

改規格 → 只改 schema.json：
  - weekly_update.py 產生的提示詞（{{SPEC}}）與欄位驗證會自動跟著變；
  - process_inbox.py 的分類值跟著變；
  - check_schema.py 會檢查資料檔與 index.html 是否與規格一致（GitHub Actions 每次都跑）。
"""
import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA = json.load(open(os.path.join(ROOT, 'site', 'data', 'schema.json'), encoding='utf-8'))

CATS = [c['code'] for c in SCHEMA['categories']]
TAGS = [t['code'] for t in SCHEMA['tags']]
STATUS = [s['code'] for s in SCHEMA['statuses']]
PARTIES = list(SCHEMA['parties'])
POLITICAL = tuple(SCHEMA['political_categories'])
SOURCE_KINDS = [k['code'] for k in SCHEMA['source_kinds']]
HOLDING_KINDS = list(SCHEMA['holding_kinds'])


def prompt_spec():
    """給 Gemini 的格式規格（Markdown），由 schema.json 產生。"""
    L = [f"（規格版本 {SCHEMA['version']}，{SCHEMA['updated']}）", '',
         '### category（只能用下列值）']
    L += [f"- `{c['code']}`：{c['desc']}" for c in SCHEMA['categories']]
    L += ['', '### tag（只能用下列值）']
    L += [f"- `{t['code']}`：{t['desc']}" for t in SCHEMA['tags']]
    L += ['', '### party（政治人物必填，事件當時所屬；不確定就省略，不可猜）', '、'.join(f'`{p}`' for p in PARTIES)]
    L += ['', '### status（依事件當下最新階段）', '| 值 | 用在什麼時候 |', '|---|---|']
    L += [f"| `{s['code']}` | {s['when']} |" for s in SCHEMA['statuses']]
    L += ['', '### 事件欄位', '| 欄位 | 說明 |', '|---|---|', '| name | ' + SCHEMA['entry_fields']['name'] + '；若「已有名稱清單」有同一對象，必須用完全相同的名稱 |',
          '| aliases | ' + SCHEMA['entry_fields']['aliases'] + ' |', '| category | categories 之一 |', '| related | ' + SCHEMA['entry_fields']['related'] + '（最多 6） |']
    for k in ('date', 'case', 'tag', 'status', 'party', 'text', 'sources'):
        L.append(f"| {k} | {SCHEMA['event_fields'][k]} |")
    L += ['', '### sources 格式', '`{"pub": "機關或媒體", "t": "標題", "url": "https://…", "kind": "' + ' | '.join(SOURCE_KINDS) + '"}`']
    L += [f"- `{k['code']}`：{k['desc']}" for k in SCHEMA['source_kinds']]
    L += ['- url 必須是你在搜尋結果中實際讀過的完整網址，不可拼湊。', '',
          '### holdings（名下事業，對象是公司、品牌、集團、企業人物、連鎖診所時必填，查不到就給空陣列）',
          '每筆：`{"name": "…", "kind": "…", "note": "…", "src": {來源同上格式}}`',
          'kind 只能是下列之一：'] + [f"- `{k}`：{SCHEMA.get('holding_kind_desc', {}).get(k, '')}" for k in HOLDING_KINDS]
    L += [f'- {r}' for r in SCHEMA['holdings_rules']]
    L += ['', '### 查證強度', *[f'- {r}' for r in SCHEMA['evidence_rules']]]
    return '\n'.join(L)
