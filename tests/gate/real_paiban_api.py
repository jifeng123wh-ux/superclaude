"""真关卡：拍板页的接口（登录、读写、附件、回话、越权、清理）。真连线上，只碰 shiyan-* 的事项，跑完删干净。
钥匙只从文件读，不打印。用法：/usr/bin/python3 tests/gate/real_paiban_api.py [直连用的 IP]"""
import json
import os
import subprocess
import sys
import tempfile

HOST = 'paiban.example.com'
BASE = 'https://' + HOST
KEY = open(os.path.expanduser('~/.superclaude_paiban_key')).read().strip()
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36'
RESOLVE = sys.argv[1:2]   # 可选：直连用的 IP（本机 DNS 还没认出新子域时）
ok = bad = 0


def call(method, path, body=None, auth=True, headers=(), raw=None):
    cmd = ['curl', '-sS', '-m', '30', '-X', method, '-A', UA, '-D', '-', '-o', '/dev/stderr']
    if RESOLVE:
        cmd += ['--resolve', '%s:443:%s' % (HOST, RESOLVE[0])]
    if auth:
        cmd += ['-H', 'Authorization: Bearer ' + KEY]
    for h in headers:
        cmd += ['-H', h]
    if body is not None:
        cmd += ['-H', 'content-type: application/json', '--data-binary', json.dumps(body, ensure_ascii=False)]
    if raw is not None:
        cmd += ['--data-binary', '@' + raw]
    p = subprocess.run(cmd + [BASE + path], capture_output=True)
    head = p.stdout.decode('utf-8', 'replace')
    lines = [l for l in head.split('\r\n') if l]
    status = int(lines[0].split()[1]) if lines and lines[0].startswith('HTTP') else 0
    hs = {l.split(':', 1)[0].lower(): l.split(':', 1)[1].strip() for l in lines[1:] if ':' in l}
    return status, hs, p.stderr


def check(name, cond, detail=''):
    global ok, bad
    if cond:
        ok += 1
    else:
        bad += 1
    print(('✓ ' if cond else '✗ ') + name + ('' if cond else '  ← ' + str(detail)[:300].replace(KEY, '<钥匙>')))


def j(b):
    try:
        return json.loads(b.decode('utf-8'))
    except Exception:
        return {}


# 没登录
s, hs, b = call('GET', '/', auth=False)
check('没登录开首页：200，是登录壳', s == 200 and '还没登录'.encode() in b and b'api/items' not in b, (s, b[:200]))
check('首页带 utf-8', 'charset=utf-8' in hs.get('content-type', ''), hs.get('content-type'))
s, hs, b = call('GET', '/api/items', auth=False)
check('没登录取事项：401', s == 401, (s, b[:200]))
s, hs, b = call('GET', '/f/shiyan-9001/f1.png', auth=False)
check('没登录取附件：401', s == 401, s)
s, hs, b = call('PUT', '/api/items/shiyan-9001', {'title': 'x'}, auth=False)
check('没登录写事项：401', s == 401, s)
s, hs, b = call('POST', '/login', {'k': '0' * 64}, auth=False)
check('错钥匙登录：401，不种 Cookie', s == 401 and 'set-cookie' not in hs, s)
s, hs, b = call('POST', '/login', {'k': KEY}, auth=False)
c = hs.get('set-cookie', '')
check('对钥匙登录：204，Cookie 带 HttpOnly / Secure / SameSite=Lax', s == 204 and all(x in c for x in ('HttpOnly', 'Secure', 'SameSite=Lax', 'Max-Age=31536000')), s)

# 用 Cookie 开首页
s, hs, b = call('GET', '/', auth=False, headers=['Cookie: k=' + KEY])
check('带 Cookie 开首页：是拍板页本体', s == 200 and '补充一句'.encode() in b and KEY.encode() not in b, (s, b[:120]))
check('首页有内容安全策略', "frame-ancestors 'none'" in hs.get('content-security-policy', ''), hs.get('content-security-policy'))

# 事项
doc = {'pid': 'shiyan', 'dept': '试验部', 'who': 'leader', 'title': '冒烟：选哪个', 'context': '背景 **粗体**\n\n![图](f1.png)',
       'options': [{'key': 'A', 'label': '甲', 'desc': '说明甲'}, {'key': 'B', 'label': '乙'}], 'recommend': 'A', 'why': '因为', 'waiting': '耽误一天',
       'files': [{'name': 'f1.png', 'url': '/f/shiyan-9001/f1.png', 'type': 'image/png'}], 'created': '2026-11-28T00:00:00+08:00', 'state': 'open', 'delivered': False}
s, hs, b = call('PUT', '/api/items/shiyan-9001', doc)
check('写事项：200', s == 200 and j(b).get('ok') is True, (s, b[:200]))
s, hs, b = call('PUT', '/api/items/Bad_ID', doc)
check('编号不合规：400', s == 400, s)
s, hs, b = call('PUT', '/api/items/shiyan-9002', {'context': '没标题'})
check('缺标题：400', s == 400, s)
s, hs, b = call('GET', '/api/items')
it = [x for x in j(b).get('items', []) if x['id'] == 'shiyan-9001']
check('取事项：有它，中文没坏，没回话', len(it) == 1 and it[0]['doc']['title'] == '冒烟：选哪个' and it[0]['answer'] is None, (s, b[:300]))

# 附件：一张 1x1 的 PNG
png = os.path.join(tempfile.mkdtemp(prefix='paiban-'), 'px.png')
open(png, 'wb').write(bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360606060000000050001a5f645400000000049454e44ae426082'))
s, hs, b = call('PUT', '/api/files/shiyan-9001/f1.png', raw=png, headers=['content-type: image/png'])
check('传附件：200', s == 200 and j(b).get('url') == '/f/shiyan-9001/f1.png', (s, b[:200]))
s, hs, b = call('PUT', '/api/files/shiyan-9001/..%2Fx', raw=png, headers=['content-type: image/png'])
check('附件名不合规：400 或 404', s in (400, 404), s)
s, hs, b = call('GET', '/f/shiyan-9001/f1.png')
check('取附件：原样、类型对、带沙盒', s == 200 and b == open(png, 'rb').read() and hs.get('content-type') == 'image/png' and 'sandbox' in hs.get('content-security-policy', ''), (s, hs))
s, hs, b = call('GET', '/f/shiyan-9001/f1.png', headers=['Range: bytes=0-7'])
check('按段取附件：206，前 8 字节', s == 206 and b == open(png, 'rb').read()[:8] and hs.get('content-range', '').startswith('bytes 0-7/'), (s, hs.get('content-range')))

# 回话（网页走 Cookie）
ck = ['Cookie: k=' + KEY]
s, hs, b = call('POST', '/api/answers/shiyan-9001', {'choice': 'Z', 'note': ''}, auth=False, headers=ck)
check('选了不存在的选项：400', s == 400, (s, b[:100]))
s, hs, b = call('POST', '/api/answers/shiyan-9001', {'choice': None, 'note': '  '}, auth=False, headers=ck)
check('没选也没写：400', s == 400, s)
s, hs, b = call('POST', '/api/answers/shiyan-9001', {'choice': 'A', 'note': '就这个'}, auth=False, headers=ck + ['Origin: https://evil.example'])
check('别的网站发来的回话：403', s == 403, s)
s, hs, b = call('POST', '/api/answers/shiyan-9009', {'choice': 'A', 'note': ''}, auth=False, headers=ck)
check('回一件不存在的事：404', s == 404, s)
s, hs, b = call('POST', '/api/answers/shiyan-9001', {'choice': 'A', 'note': ' 就这个 '}, auth=False, headers=ck + ['Origin: ' + BASE])
a1 = j(b)
check('回话：200，批注去了首尾空格', s == 200 and a1.get('choice') == 'A' and a1.get('note') == '就这个' and a1.get('ts', 0) > 0, (s, b[:200]))
s, hs, b = call('POST', '/api/answers/shiyan-9001', {'choice': None, 'note': '改主意了，都不要'}, auth=False, headers=ck)
check('改主意只写一句：200', s == 200 and j(b).get('choice') is None, (s, b[:200]))
s, hs, b = call('GET', '/api/items')
it = [x for x in j(b).get('items', []) if x['id'] == 'shiyan-9001']
check('取事项：带着最新回话', len(it) == 1 and (it[0]['answer'] or {}).get('note') == '改主意了，都不要', (s, b[:300]))
s, hs, b = call('PUT', '/api/items/shiyan-9001', dict(doc, state='withdrawn'))
s, hs, b = call('POST', '/api/answers/shiyan-9001', {'choice': 'A', 'note': ''}, auth=False, headers=ck)
check('撤回的事不能再回：409', s == 409, s)

# 清理
s, hs, b = call('DELETE', '/api/items/shiyan-9001')
check('删事项：200', s == 200, s)
s, hs, b = call('GET', '/api/items')
check('删完事项没了', s == 200 and not [x for x in j(b).get('items', []) if x['id'].startswith('shiyan-')], b[:200])
s, hs, b = call('GET', '/f/shiyan-9001/f1.png')
check('删完附件也没了：404', s == 404, s)
s, hs, b = call('GET', '/nothing')
check('别的路径：跳回首页', s == 302, s)
print('结果：%d/%d 通过' % (ok, ok + bad))
sys.exit(1 if bad else 0)
