#!/usr/bin/python3
"""真实关卡：用真的 claude 把「leader 叫员工」走一遍。手动运行，会花一点额度（全用最便宜的 haiku）。

    cd ~/agent-company && /usr/bin/python3 tests/gate/real_call.py

只碰自己建的会话（名字以「试验部」开头）；花名册、汇报都放在临时目录 ~/agent-company-gate-<时间>-<进程号>/（和正式的数据目录一样不在任何 git 仓库里）。
不论成败，结束时都在 finally 里按自己记下的后台编号和会话 ID 清理干净。每项打印「通过」或「没过」，有一项没过退出码为 1。
"""
import json
import os
import re
import sys
import traceback
import uuid

from _common import (LEAD, PREFIX, REPO, STAFF, TMP, WT_BEFORE, call, check, cleanup, diagnose, got_message, idle,
                     jobs, models, precheck, read, records, results, row, sh, sids, summary, timings, user_texts,
                     wait, worktrees)
from company import ext, paths, posts, roster, status


def write_cwds(sid, path):
    """往 path 写文件的那几条工具调用，各自记录下来的当时的 cwd（记录里没有就是 None）。"""
    out = []
    for r in records(sid):
        c = (r.get('message') or {}).get('content') if r.get('type') == 'assistant' else None
        for b in c if isinstance(c, list) else []:
            if isinstance(b, dict) and b.get('type') == 'tool_use' and (b.get('input') or {}).get('file_path') == str(path):
                out.append(r.get('cwd'))
    return out


def staff_flow():
    paths.roster_file().parent.mkdir(parents=True)
    paths.roster_file().write_text(json.dumps({'version': 1, 'depts': [{'name': PREFIX}], 'people': [
        {'id': 'shiyan', 'dept': PREFIX, 'name': '头', 'role': 'leader', 'engine': 'Claude', 'model': 'haiku'}]},
        ensure_ascii=False), encoding='utf-8')

    print('== 1. 起试验 leader ==', flush=True)
    rc, out, took = sh(['claude', '--bg', '--name', LEAD, '--model', 'haiku',
                        '这是一次自动试验，你是「试验部」的 leader。现在只回复两个字：在的。之后收到任何消息，都只回复：收到。别的什么都不做。'])
    timings.append(('起试验 leader 的 claude --bg', took))
    m = re.search(r'backgrounded · (\w+)', out)
    if m:
        jobs.append(m.group(1))
    lead_sid = None
    if m and wait(lambda: (row('id', m.group(1)) or {}).get('sessionId'), 30) is not None:
        lead_sid = row('id', m.group(1))['sessionId']
        sids.append(lead_sid)
    check('1 起了试验 leader，拿到会话 ID', lead_sid, 'rc=%d，claude --bg 用时 %.1f 秒，后台编号 %s' % (rc, took, m and m.group(1)))
    if not lead_sid:
        return
    roster.update(lambda d: roster.set_session(d, 'shiyan', LEAD, lead_sid))

    print('== 2. 新开 ==', flush=True)
    a = TMP / 'a.txt'
    # 先 cd 进仓库：后台会话的当前目录在仓库里时不许直接改仓库里的文件，验数据目录不受这条影响（第 10 项）
    rc, out, took, job = call(lead_sid, STAFF, '先用 Bash 运行 cd %s ，再在 %s 里写一个字：好。然后按规矩汇报。' % (REPO, a),
                              '--model', 'haiku')
    timings.append(('新开：superclaude call 总共（含 claude --bg 和查状态）', took))
    p = roster.find(roster.load(), PREFIX, STAFF) or {}
    sid = p.get('sid')
    if sid:
        sids.append(sid)
    check('2 新开：退出码 0', rc == 0, 'rc=%d，用时 %.1f 秒' % (rc, took))
    check('2 新开：花名册里有「小工」和它的会话 ID', sid and p.get('session') == '试验部-小工', str(p))
    if rc != 0 or not sid:
        return
    t = wait(lambda: posts.latest_report(p['id']), 120)
    rep = posts.latest_report(p['id']) or {}
    check('2 新开：120 秒内汇报出现，格式对、状态是「做完了」', t is not None and rep.get('ok') and rep.get('state') == '做完了',
          '用时 %s 秒，第一行状态 %r' % (t, rep.get('state')))
    t2 = wait(lambda: read(a) == '好', 30)
    check('2 新开：a.txt 的内容是「好」', t2 is not None, '实际 %r' % read(a))
    t3 = wait(lambda: got_message(lead_sid, '试验部-小工') and idle(sid), 150)
    check('2 新开：试验 leader 的对话记录里有小工发来的跨会话消息', t3 is not None, '汇报后又等了 %s 秒' % t3)

    print('== 10. 当前目录进了仓库之后，照样写得进数据目录 ==', flush=True)
    cwds = write_cwds(sid, rep.get('path'))
    in_repo = [c for c in cwds if c and (c == str(REPO) or c.startswith(str(REPO) + os.sep))]
    post_ok = '现状' not in posts.missing_sections(read(paths.post_file(p['id'])) or '')
    new_wt = [w for w in worktrees() if w not in WT_BEFORE]
    check('10 写汇报的那一刻，小工的当前目录在 %s 里' % REPO, in_repo, '写汇报的工具调用记录里的 cwd：%s' % cwds)
    check('10 汇报和岗位文件照样写进了数据目录，没有进 worktree', t is not None and post_ok and not new_wt,
          '岗位文件写了现状=%s，新冒出来的 worktree %s' % (post_ok, new_wt))

    print('== 3. 模型路由 ==', flush=True)
    seen = models(records(sid))
    check('3 模型路由：小工的对话记录里 message.model 含 haiku', seen and all('haiku' in x for x in seen), str(seen))
    check('3 模型路由：claude --bg 接受了 --effort high', rc == 0 and p.get('effort') == 'high', '花名册 effort=%r' % p.get('effort'))

    print('== 4. 在线 ==', flush=True)
    if not (row('sessionId', sid) or {}).get('pid'):   # 不在了再叫会真的叫醒或新开一轮，白花额度
        check('4 在线：进程活着时再叫，退出码 3', False, '小工的进程已经不在了，没有再叫')
    else:
        rc, out, _, _ = call(lead_sid, STAFF, '随便一件事')
        n = sum(1 for r in ext.agents(True) if r.get('name') == '试验部-小工')
        check('4 在线：进程活着时再叫，退出码 3', rc == 3, 'rc=%d' % rc)
        check('4 在线：没有新开第二个会话', n == 1, '叫「试验部-小工」的有 %d 个' % n)

    print('== 5. 叫醒（任务以 - 开头，顺带验第 7 项）==', flush=True)
    print('    ' + sh(['claude', 'stop', job])[1], flush=True)
    gone = wait(lambda: not (row('sessionId', sid) or {}).get('pid'), 60)
    check('5 叫醒：claude stop 之后进程不在了', gone is not None, '用了 %s 秒' % gone)
    task = '- 把 %s 的内容改成「好的」两个字，不带标点。然后按规矩汇报。' % a
    before = len(records(sid))   # 叫醒这一轮的记录从这里往后
    rc, out, took, job2 = call(lead_sid, STAFF, task)
    timings.append(('叫醒：superclaude call 总共（含 claude --resume --bg 和查状态）', took))
    check('5 叫醒：退出码 0', rc == 0, 'rc=%d，用时 %.1f 秒' % (rc, took))
    check('5 叫醒：后台编号是原会话 ID 的前 8 位', job2 == sid[:8], '编号 %s，会话 ID %s' % (job2, sid))
    if rc != 0:
        return
    t = wait(lambda: (posts.latest_report(p['id']) or {}).get('path') not in (None, rep.get('path')), 120)
    rep2 = posts.latest_report(p['id']) or {}
    check('5 叫醒：汇报更新了，状态是「做完了」', t is not None and rep2.get('state') == '做完了',
          '用时 %s 秒，%s，第一行状态 %r' % (t, rep2.get('path') and rep2['path'].name, rep2.get('state')))
    t2 = wait(lambda: read(a) == '好的', 30)
    check('5 叫醒：a.txt 是「好的」', t2 is not None, '实际 %r' % read(a))
    seen = models(records(sid)[before:])
    check('5 叫醒：这一轮的 message.model 还是 haiku（叫醒不带 --model）', seen and all('haiku' in x for x in seen), str(seen))
    got = any(('任务：\n' + task) in x for x in user_texts(sid))
    check('7 任务以 - 开头：后台会话收到的文字完整（前面加了「任务：」）', got and t2 is not None)


def pinned_new():
    print('== 8. 指定会话 ID 新开（对话位用的那组参数）==', flush=True)
    u = str(uuid.uuid4())
    sids.append(u)
    rc, out, took = sh(['claude', '-p', '-n', '试验部-指定', '--session-id', u, '--model', 'haiku', '只回答一个字：好'])
    check('8 -n、--session-id、--model 一起用：退出码 0，之后有对话记录', rc == 0 and status.has_transcript(u),
          'rc=%d，回答 %r，用时 %.1f 秒' % (rc, out[:40], took))



def main():
    if not precheck():
        return 1
    try:
        staff_flow()
        pinned_new()
    except BaseException:
        traceback.print_exc()
        results.append(False)
    finally:
        if not all(results):
            diagnose()
        cleanup()
        code = summary('== 9. 耗时（ext 里后台调用的超时是 60 秒；leader 的 Bash 工具默认 120 秒）==')
    return code


if __name__ == '__main__':
    sys.exit(main())
