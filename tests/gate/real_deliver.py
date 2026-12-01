#!/usr/bin/python3
"""真实关卡：回话自动送达、手动重连。用真的 claude（haiku）和线上拍板页，验他在拍板页上点完之后，
任务栏每分钟那一轮（`superclaude 续接 --auto`）会带着回话原文把空着的 leader 会话叫起来。
手动运行，会花一点额度，五分钟左右（其中两分钟是在等「点完后静两分钟再送」）。

    cd ~/agent-company && /usr/bin/python3 tests/gate/real_deliver.py

「他点了」用接口代点（和网页点的是同一个接口）。只碰线上 shiyan-93xx 的事项、名字以「试验部」开头的会话，跑完都删干净。
跑命令的子进程带 COMPANY_DATA=临时目录：花名册里只有试验部那一个人，碰不到老板的真会话。
三轮：1 点完不到两分钟不送；2 满两分钟送达（会话停在「等他回话」上，先停后叫、会话 ID 不变、对话里有他的原话、线上标成已送达）；
3 `superclaude 重连`：自己那一个跳过；停着的会话不带任务接回来。
每项打印「通过」或「没过」，有一项没过退出码为 1。
"""
import json
import os
import re
import subprocess
import sys
import time
import traceback

from _common import (PREFIX, REPO, TMP, check, cleanup, diagnose, jobs, note_copy, precheck, records, results, row, sh, sids,
                     stop_and_settle, summary, timings, user_texts, wait)
from company import decide, ext, paths, roster

PID, NAME = 'shiyan', PREFIX + '-送达'
# 让试验会话像真 leader 报完事那样停在「等他回话」上（state=blocked）
FIRST = '这是一次自动化测试，全程不要调用任何工具。现在只回复这一句：「试验事项报上去了，发还是等？等你定。」之后收到回话时，只回复：收到。'
ITEM = 'shiyan-9301'
USAGE = TMP / 'usage.json'


def sc(*args, **env):
    """跑 bin/superclaude。先断言数据目录在关卡的临时目录里。"""
    data = paths.data().resolve()
    assert str(data).startswith(str(TMP.resolve()) + os.sep) and os.environ['COMPANY_DATA'] == str(paths.data()), data
    t = time.time()
    r = subprocess.run([str(REPO / 'bin' / 'superclaude')] + list(args), capture_output=True, text=True, timeout=300,
                       cwd=os.path.expanduser('~'), env=dict(os.environ, COMPANY_DATA=str(data), COMPANY_USAGE=str(USAGE), **env))
    out = (r.stdout + r.stderr).strip()
    timings.append((' '.join(args), time.time() - t))
    if out:
        print('    ' + out.replace('\n', '\n    '), flush=True)
    note_copy(out + '\n' + log())
    return r.returncode, out


def log():
    try:
        return (paths.cache_dir() / 'resume.log').read_text(encoding='utf-8')
    except OSError:
        return ''


def said(sid, start=0):
    out = []
    for r in records(sid)[start:]:
        c = (r.get('message') or {}).get('content') if r.get('type') == 'assistant' else None
        if isinstance(c, list):
            out += [b.get('text') or '' for b in c if isinstance(b, dict) and b.get('type') == 'text']
        elif isinstance(c, str):
            out.append(c)
    return ''.join(out).strip()


def online():
    return next((x for x in decide._request('GET', '/api/items')['items'] if x['id'] == ITEM), None)


def local():
    return json.loads((paths.decisions_dir() / PID / '9301.json').read_text(encoding='utf-8'))


def state(sid):
    r = row('sessionId', sid) or {}
    return r.get('state'), r.get('status')


def got(sid):
    return [t for t in user_texts(sid) if '【拍板页回话】' in t]


def flow():
    paths.roster_file().parent.mkdir(parents=True)
    paths.roster_file().write_text(json.dumps({'version': 1, 'depts': [{'name': PREFIX}], 'people': [
        {'id': PID, 'dept': PREFIX, 'name': '送达', 'role': 'leader', 'engine': 'Claude', 'model': 'haiku'}]},
        ensure_ascii=False), encoding='utf-8')
    USAGE.write_text(json.dumps({'rate_limits': {'five_hour': {'used_percentage': 5, 'resets_at': time.time() + 3 * 3600},
                                                 'seven_day': {'used_percentage': 18, 'resets_at': time.time() + 4 * 86400}}}), encoding='utf-8')

    print('== 0. 准备 ==', flush=True)
    rc, out, took = sh(['claude', '--bg', '--name', NAME, '--model', 'haiku', FIRST])
    m = re.search(r'backgrounded · (\w+)', out)
    if m:
        jobs.append(m.group(1))
    sid = None
    if m and wait(lambda: (row('id', m.group(1)) or {}).get('sessionId'), 30) is not None:
        sid = row('id', m.group(1))['sessionId']
        sids.append(sid)
    check('0 起了后台会话「%s」，拿到会话 ID' % NAME, sid, 'rc=%d，输出末尾 %r' % (rc, out[-200:]))
    if not sid:
        return
    t = wait(lambda: '等你定' in said(sid) and (row('sessionId', sid) or {}).get('status') == 'idle', 90)
    check('0 会话问了「等你定」，进程空着', t is not None, '用了 %s 秒，回答 %r' % (t, said(sid)[:100]))
    wait(lambda: (row('sessionId', sid) or {}).get('state') == 'blocked', 20)
    check('0 会话停在等人回话上（state=blocked、status=idle，真 leader 等他定的时候就是这样）', state(sid) == ('blocked', 'idle'), state(sid))
    if t is None:
        return
    roster.update(lambda d: roster.set_session(d, PID, NAME, sid))
    spec = TMP / 'item.json'
    spec.write_text(json.dumps({'n': 9301, 'title': '试验：送达关卡', 'context': '关卡自动报的，跑完就删。',
                                'options': [{'key': 'A', 'label': '发', 'desc': ''}, {'key': 'B', 'label': '等', 'desc': ''}], 'recommend': 'A'},
                               ensure_ascii=False), encoding='utf-8')
    rc, out = sc('ask', PID, str(spec))
    check('0 事项报上了线上拍板页', rc == 0 and bool(online()), out)

    print('== 1. 他点完不到两分钟：不送 ==', flush=True)
    tapped = time.time()
    decide._request('POST', '/api/answers/' + ITEM, {'choice': 'B', 'note': '关卡代点：先等等'})
    pid0, count = (row('sessionId', sid) or {}).get('pid'), len(records(sid))
    rc, out = sc('续接', '--auto')
    check('1 --auto 退出码 0、什么也不打印', rc == 0 and out == '', 'rc=%d %r' % (rc, out))
    check('1 回话取回了本机，但没送：会话没动、日志没写', local().get('state') == 'answered' and local().get('delivered') is False
          and (row('sessionId', sid) or {}).get('pid') == pid0 and len(records(sid)) == count and '送回话' not in log(), log()[-200:])

    print('== 2. 满两分钟：带着原话先停后叫 ==', flush=True)
    wait_left = decide.QUIET + 3 - (time.time() - tapped)
    print('    等 %d 秒（点完后静两分钟才送）' % max(0, wait_left), flush=True)
    time.sleep(max(0, wait_left))
    rc, out = sc('续接', '--auto')
    check('2 --auto 退出码 0，日志里有「送回话 1 件」、没有「另起」', rc == 0 and '送回话 1 件' in log() and '另起' not in log(), 'rc=%d 日志 %r' % (rc, log()[-200:]))
    t = wait(lambda: got(sid), 90)
    text = (got(sid) or [''])[0]
    check('2 会话收到的话里有编号、标题、他选的和他的原话', t is not None and '[%s] 试验：送达关卡' % ITEM in text and '他选了：B（等）' in text
          and '他的原话：关卡代点：先等等' in text and '只对这些事和这些选项有效' in text, repr(text[:300]))
    t = wait(lambda: said(sid, count) and (row('sessionId', sid) or {}).get('status') == 'idle', 120)
    check('2 会话回了话，进程空着', t is not None, '用了 %s 秒，回答 %r，state/status=%s' % (t, said(sid, count)[:100], state(sid)))
    now = row('sessionId', sid) or {}
    check('2 先停后叫：进程换了、会话 ID 没变、同名的只有一行', pid0 and now.get('pid') and now['pid'] != pid0
          and len([r for r in ext.agents(True) if r.get('name') == NAME]) == 1, 'pid %s -> %s' % (pid0, now.get('pid')))
    line = online()
    check('2 线上标成已送达，且晚于他点的时刻（网页显示「提的人已收到」）', line['doc'].get('delivered') is True and line['updated'] > line['answer']['ts'], line)
    count2 = len(got(sid))
    rc, out = sc('续接', '--auto')
    time.sleep(5)
    check('2 再跑一轮不重复送', rc == 0 and len(got(sid)) == count2 and log().count('送回话') == 1, log()[-200:])
    rc, out = sc('answers', PID)
    check('2 这时 leader 自己取：没有新回话', rc == 0 and '没有新回话' in out, out)

    print('== 3. 手动重连 ==', flush=True)
    pid1, users = (row('sessionId', sid) or {}).get('pid'), len(user_texts(sid))
    rc, out = sc('重连', PID, CLAUDE_CODE_SESSION_ID=sid)
    check('3 在它自己的会话里跑：跳过自己，会话没动', rc == 0 and '跳过：这是运行命令的会话自己' in out and (row('sessionId', sid) or {}).get('pid') == pid1, out)
    stop_and_settle(sid)   # 送达后会话停在哪种状态不固定（回一句「收到」常被算成还有活 working），这里验「停着的直接接回」
    rc, out = sc('重连', PID)
    check('3 重连：退出码 0，说了重连了、没有发新任务', rc == 0 and '重连了' in out and '没有发新任务' in out, out)
    t = wait(lambda: (row('sessionId', sid) or {}).get('pid') not in (None, pid1), 60)
    time.sleep(5)
    check('3 进程又起来了、会话 ID 没变、同名只有一行、没多出一句用户的话（没花额度跑一轮）', t is not None and len(user_texts(sid)) == users
          and len([r for r in ext.agents(True) if r.get('name') == NAME]) == 1,
          'pid %s -> %s，用户记录 %d -> %d' % (pid1, (row('sessionId', sid) or {}).get('pid'), users, len(user_texts(sid))))


def main():
    if not precheck():
        return 1
    try:
        flow()
    except BaseException:
        traceback.print_exc()
        results.append(False)
    finally:
        if not all(results):
            diagnose()
        try:
            for item_id in [x['id'] for x in decide._request('GET', '/api/items')['items'] if x['id'].startswith('shiyan-93')]:
                decide._request('DELETE', '/api/items/' + item_id)
            left = [x['id'] for x in decide._request('GET', '/api/items')['items'] if x['id'].startswith('shiyan-93')]
            check('4 线上试验事项删干净', left == [], left)
        except decide.Unreachable as e:
            check('4 线上试验事项删干净', False, e)
        cleanup('4')
        code = summary('== 耗时 ==')
    return code


if __name__ == '__main__':
    sys.exit(main())
