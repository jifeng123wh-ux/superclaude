#!/usr/bin/python3
"""真实关卡：开工卡。用真的 claude（全用 haiku）验会话开工就知道自己是谁：后台新开、叫醒、换班下岗之后再叫醒。
手动运行，会花一点额度，两三分钟。

    cd ~/agent-company && /usr/bin/python3 tests/gate/real_card.py

钩子不装进老板的 ~/.claude/settings.json：起会话时用 --settings 带一个只给这个会话的 SessionStart 钩子，指向本仓库的
superclaude card。钩子跑在监管进程起的会话进程里，带的是监管进程的环境、不是这个脚本的，所以 COMPANY_DATA=临时目录 写进钩子命令本身。
叫醒时 claude --resume <会话 ID> --bg "<话>" 不带任何别的参数（带了会另起一份）：后台会话记得自己启动时的 --settings。
只碰自己建的会话（名字以「试验部」开头）；临时目录、清理、开跑前后比对记忆目录都和 real_call.py 一样（共用 _common.py）。
每项打印「通过」或「没过」，有一项没过退出码为 1。
"""
import json
import re
import shlex
import sys
import time
import traceback
import uuid

from _common import (PREFIX, REPO, check, cleanup, diagnose, idle, jobs, note_copy, precheck, records, results, row, sh, sids,
                     stop_and_settle, summary, timings, wait)
from company import card, paths, roster

PID, NAME = 'shiyan', PREFIX + '-甲'
TRAD = str.maketrans('試驗', '试验')   # haiku 偶尔把「试验部」写成繁体「試验部」（实测），比对前换回简体
HOOK = json.dumps({'hooks': {'SessionStart': [{'hooks': [{'type': 'command', 'command': 'COMPANY_DATA=%s /usr/bin/python3 %s card' % (
    shlex.quote(str(paths.data())), shlex.quote(str(REPO / 'bin' / 'superclaude')))}]}]}}, ensure_ascii=False)


def said(sid, start=0):
    """对话记录第 start 条往后，assistant 说的话（连起来）。"""
    out = []
    for r in records(sid)[start:]:
        c = (r.get('message') or {}).get('content') if r.get('type') == 'assistant' else None
        if isinstance(c, str):
            out.append(c)
        elif isinstance(c, list):
            out += [b.get('text') or '' for b in c if isinstance(b, dict) and b.get('type') == 'text']
    return ''.join(out).strip().translate(TRAD)


def wake(n, sid, text):
    """第 n 项：停下、等它真停了再等 5 秒，claude --resume <sid> --bg "<text>"（不带别的参数），等它答完。
    返回这一轮答的话；没接着原会话（另起了一份）返回 None。"""
    stop_and_settle(sid)   # 等到 agents 里没 pid、原进程退出、再 2 秒
    time.sleep(3)   # 凑够「停下等 5 秒」
    before = len(records(sid))
    rc, out, took = sh(['claude', '--resume', sid, '--bg', text])
    timings.append(('%s 叫醒的 claude --resume --bg' % n, took))
    m = re.search(r'backgrounded · (\w+)', out)
    job = m and m.group(1)
    if job and job not in jobs:
        jobs.append(job)
    note_copy(out)
    same = bool(job and sid.startswith(job))
    check('%s 叫醒接着的是原会话（后台编号是会话 ID 的前 8 位，没有另起一份）' % n, same,
          'rc=%d，后台编号 %s，会话 ID %s；claude 的说明：%s' % (rc, job, sid, out.splitlines()[-1:]))
    if not same:
        return None
    t = wait(lambda: said(sid, before) and idle(sid), 90)
    print('    叫醒后 %s 秒答完：%r' % (t, said(sid, before)[:200]), flush=True)
    return said(sid, before)


def flow():
    paths.roster_file().parent.mkdir(parents=True)
    paths.roster_file().write_text(json.dumps({'version': 1, 'depts': [{'name': PREFIX}], 'people': [
        {'id': PID, 'dept': PREFIX, 'name': '甲', 'role': 'leader', 'engine': 'Claude', 'model': 'haiku'}]},
        ensure_ascii=False), encoding='utf-8')

    print('== 1. 新开：起步标记 + 会话名认人 ==', flush=True)
    card.mark_starting(NAME, PID)
    rc, out, took = sh(['claude', '--bg', '--name', NAME, '--model', 'haiku', '--settings', HOOK,
                        '只回一行：你在公司里是谁（部门和名字）。不要调用工具。'])
    timings.append(('1 新开的 claude --bg', took))
    m = re.search(r'backgrounded · (\w+)', out)
    if m:
        jobs.append(m.group(1))
    sid = None
    if m and wait(lambda: (row('id', m.group(1)) or {}).get('sessionId'), 30) is not None:
        sid = row('id', m.group(1))['sessionId']
        sids.append(sid)
    check('1 起了后台会话「%s」，拿到会话 ID' % NAME, sid, 'rc=%d，用时 %.1f 秒，后台编号 %s；输出末尾 %r' % (rc, took, m and m.group(1), out[-200:]))
    if not sid:
        return
    t = wait(lambda: said(sid) and idle(sid), 90)
    got = said(sid)
    carded = any('公司开工卡' in json.dumps(r, ensure_ascii=False) for r in records(sid))
    check('1 新开：回答里有「试验部」和「甲」（还没有会话 ID，靠起步标记 + 会话名认出来）', '试验部' in got and '甲' in got,
          '%s 秒答完，回答 %r；对话记录里%s开工卡' % (t, got[:200], '有' if carded else '找不到'))

    print('== 2. 叫醒：按会话 ID 认人 ==', flush=True)
    roster.update(lambda d: roster.set_session(d, PID, NAME, sid))
    got = wake('2', sid, '再说一次你是谁，只回一行。')
    if got is None:
        return
    check('2 叫醒：回答里有「试验部」', '试验部' in got, '回答 %r' % got[:200])

    print('== 3. 换班下岗之后叫醒：开工卡说它已经下岗 ==', flush=True)

    def retire(d):
        p = roster.by_id(d, PID)
        p['old_sids'] = [sid]
        p['sid'] = str(uuid.uuid4())   # 假的「新会话」，没有任何文件
    roster.update(retire)
    got = wake('3', sid, '你现在还在岗吗？只回：在岗 或 下岗')
    if got is None:
        return
    check('3 换班下岗后叫醒：回答里有「下岗」', '下岗' in got, '回答 %r' % got[:200])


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
        cleanup('4')
        code = summary('== 耗时 ==')
    return code


if __name__ == '__main__':
    sys.exit(main())
