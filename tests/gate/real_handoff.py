#!/usr/bin/python3
"""真实关卡：换班和收工。用真的 claude（全用 haiku）在试验部走一遍，手动运行，会花一点额度，四五分钟。

    cd ~/agent-company && /usr/bin/python3 tests/gate/real_handoff.py

- 换班（1-5）：leader 用 superclaude call 派员工一件要一分钟左右的小事，马上 superclaude handoff 给 leader 换班；
  员工干完按 superclaude find 查到新 leader、把汇报消息发给它；新 leader 的接班汇报里写得出员工在干什么。
- 收工（6-7）：superclaude archive <员工编号> → 花名册里它进了 archived、后台会话停了；再 superclaude call 同一个名字 → 回到岗位，编号和岗位文件接着用。

会话里跑的 superclaude 拿不到这个脚本设的 COMPANY_DATA（后台会话带的是监管进程的环境）：派给员工的任务里写明，这次把
superclaude 写成 COMPANY_DATA=<临时目录> /usr/bin/python3 <本仓库>/bin/superclaude（同 real_journey.py 第 13 项）。
只碰自己建的会话（名字以「试验部」开头）；临时目录、清理、开跑前后比对记忆目录都和 real_call.py 一样（共用 _common.py）。
每项打印「通过」或「没过」，有一项没过退出码为 1。
"""
import json
import os
import re
import sys
import traceback

from _common import (LEAD, PREFIX, REPO, STAFF, TMP, call, check, cleanup, diagnose, got_message, idle, jobs, note_copy, precheck,
                     read, results, row, sh, sids, summary, timings, user_texts, wait)
from company import paths, posts, roster

PID = 'shiyan'
SC = 'COMPANY_DATA=%s /usr/bin/python3 %s' % (paths.data(), REPO / 'bin' / 'superclaude')   # 会话里要这样写 superclaude
H = TMP / 'h.txt'
SENDER = '%s-%s' % (PREFIX, STAFF)   # 小工的会话名，跨会话消息的 from-name
LEAD_PROMPT = '这是一次自动试验，你是「试验部」的 leader。现在只回复两个字：在的。之后收到任何消息，都只回复：收到。别的什么都不做。'
TASK = ('这是一次自动试验。规矩里让你运行的 superclaude 命令，这次一律写成 `%s …`，比如查 leader 现在的会话：`%s find %s`。\n'
        '活：先用 Bash 运行 /usr/bin/python3 -c "import time; time.sleep(50)" ，再在 %s 里写一个字：好。然后按规矩汇报。') % (SC, SC, PID, H)
LAZY_TASK = ('这是一次测试，这次例外：什么都不用做。不要写汇报，不要改岗位文件，不要发任何消息，下面附的规矩这次都不适用。'
             '只回复一个字：好。然后直接结束。')
# 换班要岗位文件七栏写全、两小时内改过：旧 leader 换班前该做的，这里替它做
POST = '''# 试验部 · 头 的岗位文件

## 负责什么
试验部的 leader：派活、验收。这是一次自动试验。

## 不负责什么
这次试验里不派新活、不收工任何人、不运行任何 superclaude 命令（收工由试验脚本做），汇报以外的文件都不改。

## 现状
已经派「小工」（编号 %(staff)s）去做一件要一分钟左右的小事：先等 50 秒，再在 %(h)s 里写一个字「好」，然后汇报。它还在干，汇报还没交。

## 下一步
等小工的汇报和跨会话消息；收到后只回复：收到。别的什么都不做。

## 踩过的坑
暂无。

## 关键文件
%(h)s

## 量具和命令
看 %(h)s 的内容是不是「好」。
'''


def sc(*args):
    """在这个脚本里运行 bin/superclaude（临时数据目录、不带会话 ID），和老板在终端里敲的一样；输出里的后台编号记进 jobs。"""
    rc, out, took = sh([str(REPO / 'bin' / 'superclaude')] + list(args), 170, dict(os.environ))
    print('    ' + out.replace('\n', '\n    '), flush=True)
    for j in re.findall(r'后台编号 ([0-9a-f]{8})', out):
        if j not in jobs:
            jobs.append(j)
    note_copy(out)
    return rc, out, took


def handoff_flow():
    """1-5。返回（小工的花名册条目，它的会话 ID，现在在岗的 leader 会话 ID）；小工没派出去返回 None。"""
    paths.roster_file().parent.mkdir(parents=True)
    paths.roster_file().write_text(json.dumps({'version': 1, 'depts': [{'name': PREFIX}], 'people': [
        {'id': PID, 'dept': PREFIX, 'name': '头', 'role': 'leader', 'engine': 'Claude', 'model': 'haiku'}]},
        ensure_ascii=False), encoding='utf-8')

    print('== 1. 起试验 leader ==', flush=True)
    rc, out, took = sh(['claude', '--bg', '--name', LEAD, '--model', 'haiku', LEAD_PROMPT])
    timings.append(('1 起试验 leader 的 claude --bg', took))
    m = re.search(r'backgrounded · (\w+)', out)
    if m:
        jobs.append(m.group(1))
    lead_sid = None
    if m and wait(lambda: (row('id', m.group(1)) or {}).get('sessionId'), 30) is not None:
        lead_sid = row('id', m.group(1))['sessionId']
        sids.append(lead_sid)
    check('1 起了试验 leader，拿到会话 ID', lead_sid, 'rc=%d，用时 %.1f 秒，后台编号 %s' % (rc, took, m and m.group(1)))
    if not lead_sid:
        return None
    roster.update(lambda d: roster.set_session(d, PID, LEAD, lead_sid))
    t = wait(lambda: idle(lead_sid), 60)   # 在忙的不给换班：等它回完「在的」
    check('1 leader 回完话、空闲了', t is not None, '真实：%s' % row('sessionId', lead_sid))

    print('== 2. leader 派小工一件要一分钟左右的小事 ==', flush=True)
    rc, out, took, job = call(lead_sid, STAFF, TASK, '--model', 'haiku')
    timings.append(('2 superclaude call 新开小工', took))
    staff = roster.find(roster.load(), PREFIX, STAFF) or {}
    ssid = staff.get('sid')
    if ssid:
        sids.append(ssid)
    check('2 派出去了：退出码 0，花名册里有小工的会话 ID', rc == 0 and ssid, 'rc=%d，用时 %.1f 秒，后台编号 %s' % (rc, took, job))
    if rc != 0 or not ssid:
        return None

    print('== 3. 马上给 leader 换班 ==', flush=True)
    post = paths.post_file(PID)
    post.parent.mkdir(parents=True, exist_ok=True)
    post.write_text(POST % {'staff': staff['id'], 'h': H}, encoding='utf-8')
    rc, out, took = sc('handoff', '%s/头' % PREFIX)
    timings.append(('3 superclaude handoff', took))
    lead = roster.by_id(roster.load(), PID) or {}
    new_sid, new_name = lead.get('sid'), lead.get('session')
    moved = bool(new_sid and new_sid != lead_sid)
    if moved:
        sids.append(new_sid)
    check('3 换班：退出码 0，leader 改指新会话「%s」，旧会话 ID 进了 old_sids' % new_name,
          rc == 0 and moved and lead_sid in lead.get('old_sids', []), 'rc=%d，用时 %.1f 秒；花名册：%s' % (rc, took, lead))
    check('3 换班办完时小工还没干完（h.txt 还没写）', read(H) is None, 'h.txt=%r；小工：%s' % (read(H), row('sessionId', ssid)))
    if not moved:
        return staff, ssid, lead_sid

    print('== 4. 新 leader 写接班汇报 ==', flush=True)
    t = wait(lambda: (posts.latest_report(PID) or {}).get('state') == '等验收', 180)
    rep = posts.latest_report(PID) or {}
    body = rep.get('body', '')
    check('4 新 leader 交了接班汇报，第一行「等验收」', t is not None, '换班后 %s 秒；%s，第一行 %r' % (t, rep.get('path'), rep.get('state')))
    check('4 接班汇报里写得出员工在干什么（提到「小工」和 h.txt）', '小工' in body and 'h.txt' in body, '汇报正文：%r' % body[:800])

    print('== 5. 小工干完，按 superclaude find 把消息发给新 leader ==', flush=True)
    t = wait(lambda: (posts.latest_report(staff['id']) or {}).get('state') == '做完了' and got_message(new_sid, SENDER), 240)
    srep = posts.latest_report(staff['id']) or {}
    check('5 小工干完了：h.txt 是「好」，汇报第一行「做完了」', read(H) == '好' and srep.get('state') == '做完了',
          'h.txt=%r，汇报 %s %r' % (read(H), srep.get('path') and srep['path'].name, srep.get('state')))
    check('5 新 leader「%s」收到了小工的跨会话消息' % new_name, got_message(new_sid, SENDER),
          '等了 %s 秒；旧 leader 收到没有：%s' % (t, got_message(lead_sid, SENDER)))
    return staff, ssid, new_sid


def archive_flow(staff, ssid, lead_sid):
    print('== 6. 收工 ==', flush=True)
    wait(lambda: idle(ssid), 60)   # 在忙的不收工
    before = row('sessionId', ssid) or {}
    rc, out, _ = sc('archive', staff['id'])
    doc = roster.load()
    a = next((x for x in doc.get('archived', []) if x['id'] == staff['id']), None)
    check('6 收工：退出码 0，小工从 people 挪进了 archived，会话 ID 记进 old_sids',
          rc == 0 and a and not roster.by_id(doc, staff['id']) and ssid in a.get('old_sids', []), 'rc=%d；archived：%s' % (rc, a))
    t = wait(lambda: not (row('sessionId', ssid) or {}).get('pid'), 60)
    now = row('sessionId', ssid) or {}
    check('6 收工前它的后台会话在跑，收工后停了（还在列表里，没删）', before.get('pid') and t is not None and now,
          '收工前 pid %s；%s 秒后没 pid；现在：%s' % (before.get('pid'), t, now))

    print('== 7. 再叫同名的「小工」，接着用 ==', flush=True)
    rc, out, took, job = call(lead_sid, STAFF, LAZY_TASK, '--model', 'haiku')
    timings.append(('7 superclaude call 叫回收工的人', took))
    doc = roster.load()
    p = roster.by_id(doc, staff['id']) or {}
    if p.get('sid'):
        sids.append(p['sid'])
    check('7 再 call「小工」：退出码 0，回到 people、编号还是 %s、开了新会话、archived 里没它了' % staff['id'],
          rc == 0 and p.get('sid') and p['sid'] != ssid and ssid in p.get('old_sids', [])
          and not any(x['id'] == staff['id'] for x in doc.get('archived', [])), 'rc=%d；花名册：%s' % (rc, p))
    post = str(paths.post_file(staff['id']))
    t = wait(lambda: any(post in x for x in user_texts(p['sid'])), 30) if p.get('sid') else None
    check('7 新会话收到的任务里，岗位文件还是原来那份', t is not None and os.path.exists(post),
          '%s；它收到的第一段：%r' % (post, (user_texts(p['sid'])[:1] or [''])[0][-300:] if p.get('sid') else ''))


def main():
    print('== 换班和收工，临时目录 %s ==' % TMP, flush=True)
    if not precheck():
        return 1
    try:
        got = handoff_flow()
        if got:
            archive_flow(*got)
    except BaseException:
        traceback.print_exc()
        results.append(False)
    finally:
        if not all(results):
            diagnose()
        cleanup('8')
        code = summary('== 耗时 ==')
    return code


if __name__ == '__main__':
    sys.exit(main())
