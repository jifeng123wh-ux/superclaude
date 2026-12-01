#!/usr/bin/python3
"""真实关卡：对话位跟着换班走。真 zellij（模拟终端里）+ 真 claude（haiku）+ 临时数据目录，手动运行，花一点额度，三四分钟。

    cd ~/agent-company && /usr/bin/python3 tests/gate/real_pane_follow.py

1. 右格的窗格标题：接入前、接入空闲会话后都是空的；接着正在干活的会话时 claude attach 仍会改标题（环境变量拦不住），只记录；
2. zellij 吐给终端的 OSC 0 窗口标题等于会话名（COMPANY_SESSION），不带「 | 」；
3. 对话位接着试验 leader 的后台会话时，对它真换班：换班办完后 10 秒内对话位里跑的是 claude attach <新后台编号>、旧的 attach 客户端没了；
4. 旧会话仍在 claude agents 里（只关了客户端，没停会话），对话位的画面是新会话的界面；
5. 清理：没有 gongsi-test- 会话、没有试验部会话、临时目录删了。
只碰自己建的会话（名字以「试验部」开头）和 zellij 会话（gongsi-test-pfol-<进程号>）；共用 _common.py。有一项没过退出码为 1。
"""
import json
import os
import re
import subprocess
import sys
import time
import traceback

import _common as c
from _common import LEAD, PREFIX, REPO, TMP, Driver, check, cleanup, diagnose, idle, jobs, note_copy, poll, precheck, row, sh, sids, \
    summary, timings, wait
from company import ext, paths, roster

SESSION = 'gongsi-test-pfol-%d' % os.getpid()
PID = 'shiyan'
ATTACHED = re.compile(r'←\s*(for|\d+)\s+agents')
LEAD_PROMPT = '这是一次自动试验，你是「试验部」的 leader。现在只回复两个字：在的。之后收到任何消息，都只回复：收到。别的什么都不做。'
POST = '''# 试验部 · 头 的岗位文件

## 负责什么
试验部的 leader：这是一次自动试验。

## 不负责什么
不派活、不运行任何 superclaude 命令，不改任何文件。

## 现状
没有在干的活。

## 下一步
收到任何消息，只回复：收到。

## 踩过的坑
暂无。

## 关键文件
无。

## 量具和命令
无。
'''
ui = None


def pane_text():
    try:
        return '\n'.join(ui.screen('对话位', tab=PID))
    except (AssertionError, StopIteration, ValueError):
        return ''


def pane_title():
    return ui.pane(PID, '对话位')['title']


def attach_procs():
    """ps 里所有 claude attach <编号>：{编号: [pid]}。只看，不动。"""
    out = subprocess.run(['ps', '-axo', 'pid=,command='], capture_output=True, text=True).stdout
    found = {}
    for line in out.splitlines():
        m = re.match(r'\s*(\d+)\s+.*claude\s+attach\s+([0-9a-f]{8})\s*$', line)
        if m:
            found.setdefault(m.group(2), []).append(int(m.group(1)))
    return found


def env_var(pid, name):
    out = subprocess.run(['ps', '-E', '-ww', '-o', 'command=', '-p', str(pid)], capture_output=True, text=True).stdout
    if 'PATH=' not in out:
        return '看不到'
    m = re.search(r'(?:^|\s)%s=(\S*)' % name, out)
    return m.group(1) if m else '没有'


def flow():
    global ui
    paths.roster_file().parent.mkdir(parents=True)
    paths.roster_file().write_text(json.dumps({'version': 1, 'depts': [{'name': PREFIX}], 'people': [
        {'id': PID, 'dept': PREFIX, 'name': '头', 'role': 'leader', 'engine': 'Claude', 'model': 'haiku'}]},
        ensure_ascii=False), encoding='utf-8')
    post = paths.post_file(PID)
    post.parent.mkdir(parents=True, exist_ok=True)
    post.write_text(POST, encoding='utf-8')

    print('== 1. 起试验 leader ==', flush=True)
    rc, out, took = sh(['claude', '--bg', '--name', LEAD, '--model', 'haiku', LEAD_PROMPT])
    timings.append(('1 起试验 leader', took))
    m = re.search(r'backgrounded · (\w+)', out)
    if m:
        jobs.append(m.group(1))
    lead_sid = None
    if m and wait(lambda: (row('id', m.group(1)) or {}).get('sessionId'), 30) is not None:
        lead_sid = row('id', m.group(1))['sessionId']
        sids.append(lead_sid)
    old_job = m and m.group(1)
    check('1 起了试验 leader', lead_sid, 'rc=%d %s' % (rc, out[-200:]))
    if not lead_sid:
        return
    roster.update(lambda d: roster.set_session(d, PID, LEAD, lead_sid))
    check('1 leader 回完话、空闲了', wait(lambda: idle(lead_sid), 60) is not None)

    print('== 2. 开任务栏：标题 ==', flush=True)
    ui = Driver(SESSION, CLAUDE_CODE_DISABLE_TERMINAL_TITLE='')   # 环境里不预先带这个变量，要靠对话位自己设
    took = ui.open()
    check('2 任务栏起来了', took is not None)
    if took is None:
        return
    ok = poll(lambda: PID in ui.tab_names(), 10, 0.5) and poll(lambda: ui.active_tab() == PID, 10, 0.5)
    check('2 当前页是「%s」' % PID, ok, '当前页 %s' % ui.active_tab())
    check('2 接入前：右格窗格标题为空', pane_title() == '', repr(pane_title()))
    osc = sorted(set(x.decode('utf-8', 'replace') for x in re.findall(rb'\x1b\][012];([^\x07\x1b]*)', ui.term.raw().encode())))
    check('2 zellij 发给终端的窗口标题只有会话名「%s」' % SESSION, osc == [SESSION], '收到的 OSC 0/1/2 标题：%s' % osc)

    print('== 3. 回车接进后台会话 ==', flush=True)
    ui.key(b'\r')
    attached = poll(lambda: ATTACHED.search(pane_text()), 45, 0.5)
    check('3 接进去了', attached, '屏上最后几行：%s' % [x.strip() for x in pane_text().splitlines() if x.strip()][-4:])
    procs = attach_procs()
    check('3 对话位里跑的是 claude attach %s' % old_job, old_job in procs, 'ps：%s' % procs)
    check('3 接入后：右格窗格标题仍为空', pane_title() == '', repr(pane_title()))
    for p in procs.get(old_job, []):
        print('    claude attach 进程 %d 的 CLAUDE_CODE_DISABLE_TERMINAL_TITLE = %s' % (p, env_var(p, 'CLAUDE_CODE_DISABLE_TERMINAL_TITLE')), flush=True)
    check('3 接入后窗口标题还是只有会话名', sorted(set(x.decode('utf-8', 'replace') for x in re.findall(
        rb'\x1b\][012];([^\x07\x1b]*)', ui.term.raw().encode()))) == [SESSION],
        '收到的标题：%s' % sorted(set(re.findall(r'\x1b\][012];([^\x07\x1b]*)', ui.term.raw()))))
    if not attached:
        return

    print('== 4. 对它真换班 ==', flush=True)
    rc, out, took = sh([str(REPO / 'bin' / 'superclaude'), 'handoff', '%s/头' % PREFIX], 170, dict(os.environ))
    print('    ' + out.replace('\n', '\n    '), flush=True)
    note_copy(out)
    timings.append(('4 superclaude handoff', took))
    lead = roster.by_id(roster.load(), PID) or {}
    new_sid = lead.get('sid')
    moved = bool(new_sid and new_sid != lead_sid)
    if moved:
        sids.append(new_sid)
    r = row('sessionId', new_sid) if moved else None
    new_job = r and r.get('id')
    if new_job and new_job not in jobs:
        jobs.append(new_job)
    check('4 换班：退出码 0，花名册指向新会话', rc == 0 and moved and new_job, 'rc=%d 花名册：%s' % (rc, lead))
    if not (moved and new_job):
        return
    t = wait(lambda: new_job in attach_procs(), 10)
    check('4 换班办完 10 秒内对话位里跑的是 claude attach %s' % new_job, t is not None, '用了 %s 秒；ps：%s' % (t, attach_procs()))
    check('4 旧的 attach 客户端（%s）没了' % old_job, poll(lambda: old_job not in attach_procs(), 10, 0.5), 'ps：%s' % attach_procs())

    print('== 5. 旧会话还在，画面是新会话 ==', flush=True)
    old = row('sessionId', lead_sid)
    check('5 旧会话还在 claude agents 里（只关了客户端，没停会话）', bool(old), '旧会话：%s' % ((old and (old.get('id'), old.get('state'), old.get('pid'))),))
    shown = poll(lambda: ATTACHED.search(pane_text()), 30, 0.5)
    text = pane_text()
    check('5 对话位画面是新会话的界面（不是说明屏、没有乱码）', shown and '按回车' not in text and '�' not in text,
          '屏上最后几行：%s' % [x.strip() for x in text.splitlines() if x.strip()][-5:])
    for p in attach_procs().get(new_job, []):
        print('    新 claude attach 进程 %d 的 CLAUDE_CODE_DISABLE_TERMINAL_TITLE = %s' % (p, env_var(p, 'CLAUDE_CODE_DISABLE_TERMINAL_TITLE')), flush=True)
    print('    换班后窗格标题 %r；终端收到过的标题 %s' % (pane_title(), sorted(set(re.findall(r'\x1b\][012];([^\x07\x1b]*)', ui.term.raw())))), flush=True)
    # 实测：claude attach 接着一个正在干活的会话时，不管有没有 CLAUDE_CODE_DISABLE_TERMINAL_TITLE=1（上面 ps 看到进程里确实有），
    # 都会随会话状态变化发 OSC 0 标题（「✳ 会话名」）。所以这里只记录，不当检查项；已知局限
    print('    记录（不算检查项）：干活中的会话会让 attach 改标题，环境变量拦不住', flush=True)


def main():
    print('== 对话位跟换班 + 窗口名，临时目录 %s ==' % TMP, flush=True)
    if not precheck():
        return 1
    try:
        flow()
    except BaseException:
        traceback.print_exc()
        c.results.append(False)
    finally:
        if not all(c.results):
            diagnose()
        try:
            if ui:
                ui.close()
        except Exception as e:
            print('关任务栏出错：%r' % e)
        cleanup('6')
        c.leftovers_check('6')
        code = summary('== 耗时 ==')
    return code


if __name__ == '__main__':
    sys.exit(main())
