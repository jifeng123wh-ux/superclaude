"""真关卡：命令行（ask / answers / 拍板）和线上拍板页接起来走一遍。
真连线上，只碰 shiyan-92xx 的事项，跑完删干净；数据目录用临时的，不碰真花名册。钥匙只从文件读，不打印。
「他点了」用接口代点（和网页点的是同一个接口）；网页上真点由 real_paiban_page.js 管。
用法：/usr/bin/python3 tests/gate/real_paiban.py"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
TMP = Path(tempfile.mkdtemp(prefix='paiban-gate-'))
for k in list(os.environ):
    if k.startswith(('CLAUDE', 'COMPANY_', 'ZELLIJ')):
        del os.environ[k]
os.environ['COMPANY_DATA'] = str(TMP / 'data')

from company import decide, paths, roster  # noqa: E402

BIN = str(REPO / 'bin' / 'superclaude')
ok = bad = 0


def check(name, cond, detail=''):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print(('✓ ' if cond else '✗ ') + name + ('' if cond else '  ← ' + str(detail)[:300]))


def sc(*args, **env):
    p = subprocess.run(['/usr/bin/python3', BIN] + list(args), capture_output=True, text=True, timeout=120, env=dict(os.environ, **env))
    return p.returncode, p.stdout + p.stderr


def spec(name, **data):
    f = TMP / name
    f.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    return str(f)


def online(item_id):
    return next((x for x in decide._request('GET', '/api/items')['items'] if x['id'] == item_id), None)


def local(n):
    return json.loads((paths.decisions_dir() / 'shiyan' / ('%d.json' % n)).read_text(encoding='utf-8'))


def tap(item_id, choice, note=''):   # 代他点一下
    return decide._request('POST', '/api/answers/' + item_id, {'choice': choice, 'note': note})


def add_people(doc):
    doc['depts'].append({'name': '试验部'})
    doc['people'].append({'id': 'shiyan', 'dept': '试验部', 'name': 'leader', 'role': 'leader', 'engine': 'Claude', 'model': 'opus'})
    doc['people'].append({'id': 'shiyan-yg', 'dept': '试验部', 'name': '员工', 'role': 'staff', 'engine': 'Claude', 'model': 'sonnet'})


key = paths.paiban_key_file().read_text(encoding='utf-8').strip()
roster.update(add_people)
png = TMP / '示意图.png'
png.write_bytes(bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc000000301010018dd8db00000000049454e44ae426082'))
OPTS = [{'key': 'A', 'label': '发', 'desc': '今晚就发'}, {'key': 'B', 'label': '等', 'desc': '等下周'}]
try:
    # 1. 上报 → 线上看得到，附件能取，正文里的文件名换成了线上的名字
    code, out = sc('ask', 'shiyan', spec('a.json', n=9201, title='试验：发不发', context='看图：\n\n![示意](示意图.png)', options=OPTS,
                                         recommend='A', why='早发早好', waiting='晚一天少一天', files=[str(png)]))
    check('上报成功，回了编号和拍板页地址', code == 0 and 'shiyan-9201' in out and paths.paiban_url() in out, out)
    check('输出里没有钥匙', key not in out)
    row = online('shiyan-9201')
    doc = (row or {}).get('doc', {})
    check('线上有这件事，字段齐', bool(row) and doc.get('title') == '试验：发不发' and doc.get('dept') == '试验部' and doc.get('recommend') == 'A'
          and doc.get('state') == 'open' and row['answer'] is None, row)
    check('线上没有本机专用的字段', not ({'pushed', 'answer', 'answers'} & set(doc)) and set(doc.get('files', [{}])[0]) == {'name', 'url', 'type'}, doc)
    check('正文里的图换成了线上文件名', '![示意](f1.png)' in doc.get('context', ''), doc.get('context'))
    status, body = decide._http('GET', '/f/shiyan-9201/f1.png')
    check('附件取回来和原文件一样', body == png.read_bytes(), len(body))
    code, out = sc('answers')
    check('汇总：1 件没回', code == 0 and '1 件没回，0 件回了没送达' in out, out)
    code, out = sc('inbox')
    check('「等你的事」清单里有它，带选项和推荐', '[shiyan-9201] 试验：发不发｜A 发 / B 等｜推荐 A' in out and '• •' not in out, out)

    # 2. 他点了 → 取回话 → 线上标成已送达；再取一次没有新的
    tap('shiyan-9201', 'B', '先等等，下周一再说')
    code, out = sc('answers', 'shiyan')
    check('取到他的回话：选项、原话、时间', code == 0 and '[shiyan-9201] 试验：发不发' in out and '他选了：B（等）' in out
          and '他的原话：先等等，下周一再说' in out and '回话时间：' in out, out)
    row = online('shiyan-9201')
    check('线上标成已送达，且晚于他点的时刻（网页据此显示「提的人已收到」）', row['doc'].get('state') == 'answered' and row['doc'].get('delivered') is True
          and row['updated'] > row['answer']['ts'], row)
    code, out = sc('answers', 'shiyan')
    check('再取一次：没有新回话', code == 0 and '没有新回话' in out, out)

    # 3. 他改主意 → 又是一条新回话；本机两次都留着
    tap('shiyan-9201', 'A')
    row = online('shiyan-9201')
    check('他改了之后，线上回话晚于上次送达（网页变回「还没送到」）', row['answer']['ts'] > row['updated'], row)
    code, out = sc('answers', 'shiyan')
    check('取到改后的回话', '他选了：A（发）' in out and '他的原话' not in out, out)
    check('本机两次回话都留着', [a['choice'] for a in local(9201)['answers']] == ['B', 'A'], local(9201)['answers'])

    # 4. 断网上报：存本机、退出码 5；网好了一同步就补上
    code, out = sc('ask', 'shiyan', spec('b.json', title='试验：断网时报的'), COMPANY_PAIBAN_URL='https://127.0.0.1:9')
    check('断网：退出码 5，说了已存本机', code == 5 and '已存本机' in out, (code, out))
    check('断网：本机有 shiyan-9202，线上没有', local(9202)['pushed'] is False and online('shiyan-9202') is None)
    code, out = sc('answers')
    check('网好了：同步补推上去', bool(online('shiyan-9202')) and local(9202)['pushed'] is True and '1 件没回' in out, out)

    # 5. 改内容、撤回
    code, out = sc('ask', '--update', 'shiyan-9202', spec('b2.json', title='试验：改过的标题', options=OPTS))
    check('更新后线上是新标题', code == 0 and online('shiyan-9202')['doc']['title'] == '试验：改过的标题', out)
    code, out = sc('ask', '--withdraw', 'shiyan-9202', '不用定了')
    row = online('shiyan-9202')
    check('撤回后线上是撤回状态并带原因', code == 0 and row['doc']['state'] == 'withdrawn' and row['doc']['withdrawn_why'] == '不用定了', row)

    # 6. 拦得住的
    code, out = sc('ask', 'shiyan-yg', spec('c.json', title='员工想直接报'))
    check('员工不能直接上报（退出码 2）', code == 2 and 'leader' in out and online('shiyan-yg-1') is None, (code, out))
    code, out = sc('ask', 'shiyan', spec('d.json', title='推荐写错了', options=OPTS, recommend='C'))
    check('推荐不是选项之一：退出码 2，不留文件', code == 2 and not (paths.decisions_dir() / 'shiyan' / '9203.json').exists(), (code, out))
    code, out = sc('拍板', '--url')
    check('拍板 --url 只印地址', (code, out) == (0, paths.paiban_url() + '\n'), out)
    code, out = sc('ask', 'shiyan', spec('e.json', title='没钥匙时报的'), COMPANY_PAIBAN_KEY_FILE=str(TMP / '没有这个文件'))
    check('没有钥匙文件：退出码 5，说拍板页还没装好，事项留在本机', code == 5 and '还没装好' in out and local(9203)['pushed'] is False, (code, out))
finally:
    left = []
    try:
        for item_id in [x['id'] for x in decide._request('GET', '/api/items')['items'] if x['id'].startswith('shiyan-92')]:
            decide._request('DELETE', '/api/items/' + item_id)
        left = [x['id'] for x in decide._request('GET', '/api/items')['items'] if x['id'].startswith('shiyan-')]
        status, body = 0, b''
        try:
            status, body = decide._http('GET', '/f/shiyan-9201/f1.png')
        except decide.Unreachable:
            pass
        check('收尾：线上试验事项和附件都删干净', left == [] and not body, (left, len(body)))
    except decide.Unreachable as e:
        check('收尾：线上试验事项删干净', False, e)
print('临时目录 ' + str(TMP))
print('结果：%d/%d 通过' % (ok, ok + bad))
sys.exit(1 if bad else 0)
