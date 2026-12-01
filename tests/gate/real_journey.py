#!/usr/bin/python3
"""全程演练：真 zellij（在模拟终端里）+ 真 claude + 临时数据目录 + 试验部门，把每天的用法从头走一遍。
手动运行，花一点额度（全用最便宜的 haiku），十分钟以内。

    cd ~/agent-company && /usr/bin/python3 tests/gate/real_journey.py [--upto N]

--upto N：走到第 N 项就收尾（分段调试用），清理照样做全。
只碰自己建的 claude 会话（名字以「试验部」开头）和 zellij 会话（gongsi-test-jrny-<进程号>）；
花名册、汇报放在临时目录 ~/agent-company-gate-<时间>-<进程号>/。不论成败都在 finally 里清理，规则和 real_call.py 一样（共用 _common.py）。
每项打印「通过」或「没过」，有一项没过退出码为 1。
"""
import os
import re
import subprocess
import sys
import time
import traceback
import uuid

import _common as c
from _common import (LEAD, PREFIX, REPO, STAFF, TMP, Driver, check, got_message, idle, jobs, pid_alive, poll, read, row, sh, sids,
                     stop_and_settle, timings, user_texts, wait)
from company import paths, posts, roster, status

SESSION = 'gongsi-test-jrny-%d' % os.getpid()   # zellij 的会话名最多 24 个字符（套接字路径上限），journey 放不下
LAZY = '懒工'
SELF = '自叫'   # 第 13 项：真 leader 在自己的 Bash 里叫的员工
NEW, NEW_ID = '新开', 'shiyan-xin'   # 第 9 项（续）：在对话位里按回车新开会话的人
FAKE_SID = str(uuid.uuid4())   # 第 1 项冷启动监管进程时塞进环境的「别人的会话 ID」，不属于任何会话
GRACE = 15   # 任务栏的「没交汇报」宽限期调短到这么多秒（COMPANY_REPORT_GRACE）
ATTACHED = re.compile(r'←\s*(for|\d+)\s+agents')   # claude attach 接进后台会话后，底下提示行里稳定能认出的字样（实测）
LEAD_PROMPT = ('这是一次自动试验，你是「试验部」的 leader。现在只回复两个字：在的。'
               '之后收到员工发来的跨会话消息，只回复：收到。除非我另有交代，别的什么都不做。')
LEAD_RELAY = ('下面是你刚才运行 superclaude call 小工 得到的输出。请照它说的做：用跨会话消息给会话「试验部-小工」发一条，'
              '内容是任务「%s」，后面原样附上输出里从「——公司的规矩——」开始的那一段。只发这一条，发完只回复：已发。\n\n%s')
LAZY_TASK = ('这是一次测试，这次例外：什么都不用做。不要写汇报，不要改岗位文件，不要发任何消息，下面附的规矩这次都不适用。'
             '只回复一个字：好。然后直接结束。')
os.environ['COMPANY_REPORT_GRACE'] = str(GRACE)   # 任务栏从这个脚本的环境起，跟着用
ui = None


def head(n, title, upto):
    if n > upto:
        return False
    print('== %d. %s ==' % (n, title), flush=True)
    return True


def open_ui():
    global ui
    ui = Driver(SESSION)
    return ui.open()


def pane_text():
    try:
        return '\n'.join(ui.screen('对话位'))
    except (AssertionError, StopIteration, ValueError):
        return ''


def raw(sid):
    r = row('sessionId', sid)
    return 'kind=%s state=%s status=%s pid=%s' % (r.get('kind'), r.get('state'), r.get('status'), r.get('pid')) if r else '没有这个会话'


def agree(pid):
    """任务栏上这个人的状态，和现查的真实状态用 status.of 算出来的一致吗：（一致吗，界面上的，算出来的）。
    现查一次写进任务栏共用的状态缓存，等它用上再读画面；状态正好在变就隔几秒再来，最多三轮。"""
    for _ in range(3):
        p = roster.by_id(roster.load(), pid)
        want = status.of(p, status.snapshot(max_age=0), posts.latest_report(pid))[1]
        time.sleep(2)
        got = ui.rows().get((p.get('dept', ''), p['name']))
        if got == want:
            break
        time.sleep(2)
    return got == want, got, want


def ready_to_enter(pid, title):
    """按回车之前：当前页是这个人那页，对话位上是他的说明屏，而且回车是去接他的后台会话。
    不满足就别按：回车可能落在别人（比如总裁办公室）的对话位上，起一个清理名单之外的真会话。"""
    text = pane_text()
    return ui.active_tab() == pid and title in text and '按回车，把它接到这里看细节' in text


def ours():
    """现在「试验部」开头的后台会话：{后台编号: 那一行}。"""
    return {r.get('id'): r for r in c.ext.agents(True) if str(r.get('name') or '').startswith(PREFIX)}


def click(name, pid):
    """点任务栏上的这个人，等当前标签页切到他那页。返回切过去没有。"""
    ui.click_person(name)
    return poll(lambda: ui.active_tab() == pid, 6, 0.3)


def statuses(name, until, limit):
    """每秒读一次任务栏上 name 的状态，记下先后出现过的（去掉相邻重复），until(序列) 成立或到点就停。"""
    seen, end = [], time.time() + limit
    while time.time() < end:
        try:
            s = ui.rows().get((PREFIX, name))
        except (AssertionError, StopIteration, ValueError):
            s = None
        if s and (not seen or seen[-1] != s):
            seen.append(s)
        if until(seen):
            break
        time.sleep(1)
    return seen


def reopen_keeps_new():
    """第 9 项（续）：对话位里按回车新开一个会话、接着时 superclaude 重开，它还在后台列表里（对话位里的会话一律在后台）。
    返回任务栏还在不在（重开没起来就别往下走）。"""
    print('== 9（续）. 对话位里新开一个会话，接着时 superclaude 重开，它还在后台 ==', flush=True)
    name = '%s-%s' % (PREFIX, NEW)
    roster.update(lambda d: d['people'].append({'id': NEW_ID, 'dept': PREFIX, 'name': NEW, 'role': 'staff', 'engine': 'Claude',
                                                'model': 'haiku'}))
    went = poll(lambda: NEW_ID in ui.tab_names() and (PREFIX, NEW) in ui.rows(), 15, 0.5) and click(NEW, NEW_ID)
    ok = went and poll(lambda: ('开一个新会话「%s」' % name) in pane_text(), 10, 0.5)
    check('9 花名册加上「%s」，点它：对话位写着按回车在后台开一个新会话「%s」' % (NEW, name), ok,
          '当前页 %s；对话位前几行：%s' % (ui.active_tab(), pane_text().strip().splitlines()[:5]))
    if not ok:
        return True   # 不按回车
    had = ours()
    ui.key(b'\r')
    attached = poll(lambda: ATTACHED.search(pane_text()), 45, 0.5)
    extra = {j: r for j, r in ours().items() if j not in had}
    for j, r in extra.items():
        if j not in jobs:
            jobs.append(j)
        if r.get('sessionId') and r['sessionId'] not in sids:
            sids.append(r['sessionId'])
    new_sid = (roster.by_id(roster.load(), NEW_ID) or {}).get('sid')
    check('9 按回车：后台新开了「%s」、接进了对话位，花名册记上了它的会话 ID' % name,
          attached and new_sid and [r.get('sessionId') for r in extra.values()] == [new_sid],
          '新起的后台会话：%s；花名册里的会话 ID %s；屏上最后几行：%s' % (
              {j: (r.get('name'), r.get('sessionId')) for j, r in extra.items()}, new_sid,
              [x.strip() for x in pane_text().splitlines() if x.strip()][-4:]))
    if not (attached and new_sid):
        return True
    old, t = ui.term, time.time()
    ui.term = ui.term_class([c.BIN, '重开'], ui.env)   # 他在终端里敲 superclaude 重开：删掉 zellij 会话（对话位里的 attach 跟着没了）再开
    up = ui.term.wait('Week', 30)
    took = time.time() - t
    old.close()   # 旧的客户端随会话被删已经退了
    time.sleep(3)
    r = row('sessionId', new_sid) or {}
    check('9 接在对话位里时 superclaude 重开：任务栏重新起来，「%s」还在后台列表里、还在跑、没出错' % name,
          up and r.get('kind') == 'background' and r.get('pid') and r.get('state') != 'failed',
          '重开用了 %.1f 秒；真实：%s' % (took, raw(new_sid)))
    return bool(up)


def daemon_state():
    out = subprocess.run(['claude', 'daemon', 'status'], capture_output=True, text=True, env=c.claude_env()).stdout.strip()
    return (out.splitlines() or ['?'])[0]


def env_var(pid, name):
    """进程 pid 环境里 name 的值（ps -E 看）：有就是值，没有这个变量是「没有」，环境变量看不到是「看不到」。"""
    out = subprocess.run(['ps', '-E', '-ww', '-o', 'command=', '-p', str(pid)], capture_output=True, text=True).stdout
    if 'PATH=' not in out:
        return '看不到'
    m = re.search(r'(?:^|\s)%s=(\S*)' % name, out)
    return m.group(1) if m else '没有'


def daemon_pid():
    m = re.search(r'pid:\s*(\d+)', subprocess.run(['claude', 'daemon', 'status'], capture_output=True, text=True,
                                                    env=c.claude_env()).stdout)
    return m and int(m.group(1))


cold = {}   # 第 1 项：开跑前监管进程的状态，起 leader 时是不是冷启动


def journey(upto):
    if not head(1, '准备：起试验 leader（环境里带着一个别人的会话 ID；监管进程没在跑时就是冷启动后的第一次调用）', upto):
        return
    # 第 13 项要的最坏情况：监管进程从某个会话的 Bash 里冷启动，带着那个会话的 CLAUDE_CODE_SESSION_ID。
    # 上线后老板的后台会话常驻，监管进程一直在跑：不等它退，直接开始，第 13 项照实打印
    daemon = [daemon_state()]
    cold.update(state=daemon[0], cold='not running' in daemon[0])
    roster.update(lambda d: d.update(depts=[{'name': PREFIX}], people=[
        {'id': 'zongkong', 'name': '总裁办公室', 'role': 'console', 'engine': 'Claude', 'model': 'haiku'},
        {'id': 'shiyan', 'dept': PREFIX, 'name': '头', 'role': 'leader', 'engine': 'Claude', 'model': 'haiku'}]))
    rc, out, took = sh(['claude', '--bg', '--name', LEAD, '--model', 'haiku', LEAD_PROMPT],
                       env=dict(c.claude_env(), CLAUDE_CODE_SESSION_ID=FAKE_SID))
    timings.append(('1 起试验 leader 的 claude --bg（开跑前监管进程：%s）' % (daemon or ['?'])[0], took))
    m = re.search(r'backgrounded · (\w+)', out)
    if m:
        jobs.append(m.group(1))
    lead_sid = None
    if m and wait(lambda: (row('id', m.group(1)) or {}).get('sessionId'), 30) is not None:
        lead_sid = row('id', m.group(1))['sessionId']
        sids.append(lead_sid)
        roster.update(lambda d: roster.set_session(d, 'shiyan', LEAD, lead_sid))
    check('1 起了试验 leader，拿到会话 ID', lead_sid, 'rc=%d，claude --bg 用时 %.1f 秒（开跑前监管进程：%s），后台编号 %s'
          % (rc, took, (daemon or ['?'])[0], m and m.group(1)))
    if not lead_sid:
        return

    if not head(2, '打开任务栏', upto):
        return
    took = open_ui()
    check('2 任务栏起来了', took is not None, '用了 %s 秒' % took if took is not None else '模拟终端末尾：%r' % ui.term.text()[-600:])
    if took is None:
        return
    wait(lambda: idle(lead_sid), 60)   # 先等它回完「在的」，免得正赶上忙闲切换
    ok, got, want = agree('shiyan')
    rows = ui.rows()
    check('2 画面上有「试验部」和 leader「头」，状态和 claude agents 的真实状态对得上', ok and ('', '总裁办公室') in rows,
          '界面 %r，算出 %r；真实：%s；画面上的人：%s' % (got, want, raw(lead_sid), sorted(rows)))

    if not head(3, 'leader 叫员工', upto):
        return
    b = TMP / 'b.txt'
    rc, out, took, job = c.call(lead_sid, STAFF, '在 %s 里写一个字：好。然后用 Bash 运行 sleep 20 。然后按规矩汇报。' % b, '--model', 'haiku')
    timings.append(('3 superclaude call 新开小工（含 claude --bg 和查会话 ID）', took))
    called = time.time()
    staff = roster.find(roster.load(), PREFIX, STAFF) or {}
    sid = staff.get('sid')
    if sid:
        sids.append(sid)
    check('3 leader 叫小工：退出码 0，花名册里有它的会话 ID', rc == 0 and sid, 'rc=%d，用时 %.1f 秒，后台编号 %s' % (rc, took, job))
    if rc != 0 or not sid:
        return
    title = roster.title(staff)   # 对话位说明屏的标题：试验部 · 小工

    if not head(4, '任务栏不用重开就出现小工', upto):
        return
    t = ui.wait_status(PREFIX, STAFF, '在忙', 10)
    tab = poll(lambda: staff['id'] in ui.tab_names(), 3)
    check('4 call 返回后几秒内任务栏出现「小工」、状态「在忙」，zellij 多了它的标签页', t is not None and tab,
          'call 返回后 %s 秒看到在忙；标签页 %s；真实：%s' % (t, ui.tab_names(), raw(sid)))

    if not head(5, '干完变成「做完了」', upto):
        return
    t = wait(lambda: posts.latest_report(staff['id']), 150)
    rep1 = posts.latest_report(staff['id']) or {}
    t2 = ui.wait_status(PREFIX, STAFF, '做完了', 150)
    check('5 小工交了汇报（第一行「做完了」），任务栏上变成「做完了」', rep1.get('state') == '做完了' and t2 is not None,
          '派活后 %.0f 秒任务栏变成做完了（等汇报 %s 秒，汇报第一行 %r）；b.txt=%r' % (time.time() - called, t, rep1.get('state'), read(b)))
    if t2 is None:
        return

    if not head(6, '点开看汇报', upto):
        return
    went = click(STAFF, staff['id'])
    shown = poll(lambda: '最近一次汇报' in pane_text() and '│ 做完了' in pane_text(), 8, 0.5)
    check('6 点「小工」：当前标签页切到它，对话位上有「最近一次汇报」和第一行「做完了」', went and shown,
          '当前页 %s；对话位前几行：%s' % (ui.active_tab(), pane_text().strip().splitlines()[:6]))
    if not went:
        return

    if not head(7, '接进后台会话，再退回说明屏', upto):
        return
    ok = poll(lambda: ready_to_enter(staff['id'], title), 6, 0.5)
    check('7 按回车之前：当前页是小工那页，对话位是它的说明屏、回车去接它的后台会话', ok,
          '当前页 %s；对话位前几行：%s' % (ui.active_tab(), pane_text().strip().splitlines()[:5]))
    if not ok:
        return   # 不按回车
    ui.key(b'\r')
    attached = poll(lambda: ATTACHED.search(pane_text()), 30, 0.5)
    inside = [x.strip() for x in pane_text().splitlines() if x.strip()][-4:]
    check('7 在对话位按回车：接进后台会话（屏上出现 Claude Code 的界面「%s」）' % '← … agents', attached, '屏上最后几行：%s' % inside)
    if not attached:
        return
    ui.key(b'\x1a')
    back = poll(lambda: '这是一个后台会话' in pane_text(), 10, 0.5)
    still = (row('sessionId', sid) or {}).get('pid')
    check('7 按 Ctrl+Z 回到说明屏，后台会话还在跑', back and still, '回到说明屏 %s；真实：%s' % (back, raw(sid)))
    if not back:
        return

    if not head(8, '关掉任务栏，会话不受影响', upto):
        return
    ui.close()
    time.sleep(3)
    rs = {s: row('sessionId', s) or {} for s in (lead_sid, sid)}
    check('8 删掉 zellij 测试会话之后，leader 和小工都还在、都没出错', all(r.get('pid') and r.get('state') != 'failed' for r in rs.values()),
          'leader：%s；小工：%s' % (raw(lead_sid), raw(sid)))

    if not head(9, '重开，状态都在', upto):
        return
    took = open_ui()
    t = ui.wait_status(PREFIX, STAFF, '做完了', 10) if took is not None else None
    shown = t is not None and click(STAFF, staff['id']) and poll(lambda: '│ 做完了' in pane_text(), 8, 0.5)
    check('9 重开后小工还在、还是「做完了」，点开汇报还在', shown, '起来用了 %s 秒；%s 秒看到做完了；对话位前几行：%s'
          % (took, t, pane_text().strip().splitlines()[:6]))
    if not shown:
        return
    if not reopen_keeps_new():
        return

    if not head(10, 'leader 给空闲的后台员工发跨会话消息，员工会开工', upto):
        return
    online = idle(sid) and (row('sessionId', sid) or {}).get('pid')
    c2 = TMP / 'c.txt'
    task = '把 %s 的内容写成一个字：二。然后用 Bash 运行 sleep 15 。然后按规矩汇报。' % c2
    rc, out, _, _ = c.call(lead_sid, STAFF, task, '--model', 'haiku')
    check('10 小工在线空闲时再叫：退出码 3，输出让 leader 用跨会话消息发', online and rc == 3 and '跨会话消息' in out,
          '叫之前小工：%s；rc=%d' % (raw(sid), rc))
    if rc != 3:
        return
    # claude --resume <会话 ID> --bg：原会话停着时接着原会话（同一个 ID，输出 note: woke session …）；还在跑时另起一份
    # （输出 note: … is already running in the background, so this started a copy as …）。所以照 real_call.py 第 5 项，先停掉 leader、
    # 等它真的停下再叫（stop_and_settle：探路时 agents 里刚没 pid 就马上叫，四次撞上一次另起）
    stop_and_settle(lead_sid)
    rc, out, took = sh(['claude', '--resume', lead_sid, '--bg', LEAD_RELAY % (task, out)])
    m = re.search(r'backgrounded · (\w+)', out)
    new = m and m.group(1)
    if new and new not in jobs:
        jobs.append(new)
    c.note_copy(out)
    timings.append(('10 claude --resume <leader> --bg（leader 停着时）', took))
    check('10 叫醒 leader 让它去发：接着的是原会话（后台编号是它会话 ID 的前 8 位）', new and lead_sid.startswith(new),
          'rc=%d，后台编号 %s，leader 会话 ID %s；claude 的说明：%s' % (rc, new, lead_sid, out.splitlines()[-1:] if out else out))
    if new and not lead_sid.startswith(new):   # 等够了还另起一份：留现场证据
        wait(lambda: (row('id', new) or {}).get('sessionId'), 15)
        print('    现场：claude --resume --bg 的完整输出：%r' % out)
        for r in c.ext.agents(True):
            if r.get('id') == new or r.get('sessionId') == lead_sid:
                print('    现场：%s' % {k: r.get(k) for k in ('id', 'name', 'kind', 'state', 'status', 'pid', 'sessionId', 'startedAt')})
    seen = statuses(STAFF, lambda s: '在忙' in s and s[-1] == '做完了' and (posts.latest_report(staff['id']) or {}).get('path') != rep1.get('path'), 180)
    msgs = [x for x in user_texts(sid) if '<cross-session-message' in x and str(c2) in x]
    senders = [n for x in msgs for n in re.findall(r'from-name="([^"]*)"', x)]
    rep2 = posts.latest_report(staff['id']) or {}
    check('10 小工收到了「%s」发来的跨会话消息' % LEAD, senders and set(senders) == {LEAD}, '发件人：%s' % senders)
    check('10 小工干了：c.txt 是「二」', read(c2) == '二', '实际 %r' % read(c2))
    check('10 交了新的汇报（比上一份新），第一行「做完了」', rep2.get('path') not in (None, rep1.get('path'))
          and rep2.get('mtime', 0) > rep1.get('mtime', 0) and rep2.get('state') == '做完了', '%s，%r' % (rep2.get('path') and rep2['path'].name, rep2.get('state')))
    check('10 任务栏上先「在忙」后「做完了」', '在忙' in seen and seen[-1] == '做完了' and seen.index('在忙') < len(seen) - 1,
          '依次看到：%s' % seen)

    if not head(11, '已停的后台会话还能不能接进去', upto):
        return
    old, gone = stop_and_settle(sid)   # 第 10 项的等法：不然回车正落在「监管进程还算它在跑」那几秒里，接到的是没退干净的旧进程
    check('11 claude stop 之后小工没有 pid 了，原进程 %s 也退了' % old.get('pid'), gone is not None and not pid_alive(old.get('pid')),
          '没 pid 用了 %s 秒；真实：%s' % (gone, raw(sid)))
    t = ui.wait_status(PREFIX, STAFF, '做完了', 10)
    check('11 任务栏上小工显示汇报的状态「做完了」', t is not None, '界面：%r' % ui.rows().get((PREFIX, STAFF)))
    if ui.active_tab() != staff['id']:
        click(STAFF, staff['id'])
    ok = poll(lambda: ready_to_enter(staff['id'], title), 6, 0.5)
    before = [x.strip() for x in pane_text().splitlines() if x.strip()][:5]
    check('11 按回车之前：当前页是小工那页，对话位是它的说明屏、回车去接它的后台会话', ok, '当前页 %s；对话位：%s' % (ui.active_tab(), before))
    if not ok:
        return   # 不按回车
    had = ours()
    ui.key(b'\r')
    attached = poll(lambda: ATTACHED.search(pane_text()), 40, 0.5)
    inside = [x.strip() for x in pane_text().splitlines() if x.strip()][-4:]
    poll(lambda: (row('sessionId', sid) or {}).get('pid'), 10, 0.5)
    now = row('sessionId', sid) or {}
    extra = {j: r for j, r in ours().items() if j not in had}
    jobs.extend(j for j in extra if j not in jobs)   # 万一另起了，名字带「试验部」，清理认得
    check('11 已停的后台会话：按回车接进去的是原会话叫醒的新进程（后台编号、会话 ID 不变，pid 换了，没有另起一份）',
          attached and now.get('pid') and now.get('pid') != old.get('pid') and now.get('id') == old.get('id') and not extra,
          '停之前：编号 %s pid %s 会话 %s；接进去后：编号 %s pid %s 会话 %s；另起的 %s；回车前对话位：%s；回车后屏上最后几行：%s'
          % (old.get('id'), old.get('pid'), old.get('sessionId'), now.get('id'), now.get('pid'), now.get('sessionId'),
             list(extra), before, inside))
    if attached:
        ui.key(b'\x1a')
        back = poll(lambda: '这是一个后台会话' in pane_text(), 10, 0.5)
        check('11 接进去后按 Ctrl+Z 回到说明屏', back, '真实：%s' % raw(sid))

    if not head(12, '没交汇报看得出来', upto):
        return
    rc, out, took, job = c.call(lead_sid, LAZY, LAZY_TASK, '--model', 'haiku')
    lazy = roster.find(roster.load(), PREFIX, LAZY) or {}
    if lazy.get('sid'):
        sids.append(lazy['sid'])
    check('12 叫懒工：退出码 0', rc == 0 and lazy.get('sid'), 'rc=%d，后台编号 %s' % (rc, job))
    if rc != 0 or not lazy.get('sid'):
        return
    t = wait(lambda: idle(lazy['sid']), 90)
    t2 = ui.wait_status(PREFIX, LAZY, '没交汇报', GRACE + 30)
    check('12 懒工停下之后（宽限期调成 %d 秒），任务栏上显示「没交汇报」' % GRACE, t2 is not None and not posts.latest_report(lazy['id']),
          '它 %s 秒后空闲；之后 %s 秒任务栏显示；汇报 %s；界面：%r' % (t, t2, posts.latest_report(lazy['id']), ui.rows().get((PREFIX, LAZY))))

    if not head(13, '真 leader 会话在自己的 Bash 里叫员工（监管进程是第 1 项冷启动的话，它带着别人的会话 ID）', upto):
        return
    note = '开跑前监管进程：%s；塞进去的假会话 ID %s' % (cold.get('state'), FAKE_SID)
    if cold.get('cold'):
        check('13 监管进程是第 1 项冷启动的，冷启动那条 claude --bg 的环境里带着一个别人的会话 ID', True, note)
    else:   # 监管进程本来就在跑（上线后常有）：没法造出最坏情况，只照实打印，不算一项检查
        print('    监管进程开跑前就在跑，第 1 项不是冷启动，下面验的不是最坏情况（不算检查）：%s' % note, flush=True)
    dp = daemon_pid()
    seen = env_var(dp, 'CLAUDE_CODE_SESSION_ID') if dp else '查不到监管进程'
    print('    实测：监管进程（pid %s）环境里的 CLAUDE_CODE_SESSION_ID：%s（%s）' % (
        dp, seen, '带着假的' if seen == FAKE_SID else 'claude 冷启动监管进程时没把它带过去' if seen == '没有' else '没看成'), flush=True)
    sid_file, call_file, d = TMP / 'leader-sid.txt', TMP / 'leader-call.txt', TMP / 'd.txt'
    task = '在 %s 里写一个字：三。然后按规矩汇报。' % d
    cmd = 'COMPANY_DATA=%s /usr/bin/python3 %s call %s "%s" --model haiku' % (paths.data(), REPO / 'bin' / 'superclaude', SELF, task)
    prompt = ('这是一次自动试验。请用 Bash 工具依次原样运行下面两条命令，一个字都不要改，也不要加别的命令：\n'
              '1. echo "$CLAUDE_CODE_SESSION_ID" > %s\n'
              '2. %s > %s 2>&1; echo "退出码 $?" >> %s\n'
              '两条都跑完后只回复：好。之后收到员工发来的跨会话消息，只回复：收到。') % (sid_file, cmd, call_file, call_file)
    stop_and_settle(lead_sid)   # 叫醒的 leader 进程由监管进程起，带着监管进程的环境：正是要验的情况
    rc, out, took = sh(['claude', '--resume', lead_sid, '--bg', prompt])
    m = re.search(r'backgrounded · (\w+)', out)
    if m and m.group(1) not in jobs:
        jobs.append(m.group(1))
    c.note_copy(out)
    print('    叫醒 leader：rc=%d，后台编号 %s，%s' % (rc, m and m.group(1), out.splitlines()[-1:]), flush=True)
    poll(lambda: (row('sessionId', lead_sid) or {}).get('pid'), 15, 0.5)
    proc = env_var((row('sessionId', lead_sid) or {}).get('pid'), 'CLAUDE_CODE_SESSION_ID')
    print('    实测：叫醒的 leader 进程环境里的 CLAUDE_CODE_SESSION_ID：%s（%s）' % (
        proc, '假的' if proc == FAKE_SID else '它自己的' if proc == lead_sid else '不是假的'), flush=True)
    t = wait(lambda: '退出码' in (read(call_file) or ''), 150)
    got, said = read(sid_file), read(call_file) or ''
    check('13 后台 leader 的 Bash 里 CLAUDE_CODE_SESSION_ID 是它自己的会话 ID，不是冷启动时塞进去的假的', got == lead_sid,
          'Bash 里看到 %r；leader 会话 ID %s；假的 %s；leader 进程环境里的 %s' % (got, lead_sid, FAKE_SID, proc))
    j = re.search(r'后台编号 ([0-9a-f]{8})', said)
    if j and j.group(1) not in jobs:
        jobs.append(j.group(1))
    c.note_copy(said)
    p = roster.find(roster.load(), PREFIX, SELF) or {}
    if p.get('sid'):
        sids.append(p['sid'])
    check('13 真 leader 在自己的 Bash 里 call %s（不写部门、不设会话 ID）：退出码 0' % SELF, '退出码 0' in said,
          '等了 %s 秒；它写下的输出：%r' % (t, said[-600:]))
    check('13 花名册里「试验部」下多了「%s」，有会话 ID（认出了叫的人是试验部的 leader）' % SELF, p.get('sid'), str(p))
    if not p.get('sid'):
        return
    brief = '这件事是「试验部 · 头」派给你的'
    t = wait(lambda: any(brief in x for x in user_texts(p['sid'])), 30)
    check('13 派给「%s」的任务里写的是「%s」' % (SELF, brief), t is not None,
          '它收到的第一段：%r' % (user_texts(p['sid'])[:1] or [''])[0][:300])
    t = wait(lambda: (posts.latest_report(p['id']) or {}).get('state') == '做完了' and got_message(lead_sid, '%s-%s' % (PREFIX, SELF)), 150)
    rep = posts.latest_report(p['id']) or {}
    check('13 「%s」交了汇报（第一行「做完了」），并给 leader 发了跨会话消息' % SELF, t is not None,
          '汇报 %s %r；leader 收到它的消息：%s；d.txt=%r' % (rep.get('path') and rep['path'].name, rep.get('state'),
                                                     got_message(lead_sid, '%s-%s' % (PREFIX, SELF)), read(d)))


def main():
    upto = int(sys.argv[sys.argv.index('--upto') + 1]) if '--upto' in sys.argv else 99
    print('== 全程演练，zellij 会话 %s，临时目录 %s ==' % (SESSION, TMP), flush=True)
    if not c.precheck():
        return 1
    start = time.time()
    try:
        journey(upto)
    except BaseException:
        traceback.print_exc()
        c.results.append(False)
    finally:
        if ui:
            try:
                ui.close()
            except Exception as e:
                check('14 删掉 zellij 测试会话', False, repr(e))
        if not all(c.results):
            c.diagnose()
        c.cleanup('14')
        c.leftovers_check('14')
        timings.append(('全程（含清理）', time.time() - start))
        code = c.summary('== 耗时 ==')
    return code


if __name__ == '__main__':
    sys.exit(main())
