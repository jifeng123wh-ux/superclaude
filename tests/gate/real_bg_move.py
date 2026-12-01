#!/usr/bin/python3
"""真实关卡：开在窗口里的会话按 ← 转到后台之后，任务栏自动认领它（任务 15）。
真 zellij（在模拟终端里）+ 真 claude（全用 haiku）+ 临时数据目录。手动运行，花一点额度，五分钟以内：

    cd ~/agent-company && /usr/bin/python3 tests/gate/real_bg_move.py

三个场景：
- 1-6：转过去之后任务栏认领、接进去还是原来那段对话、它自己在 Bash 里叫人还认得出是谁；
- 7：转过去一句话没说就被停掉（还没有自己的对话记录），对话位仍是「接进来」，接进去记得暗号；
- 8：任务栏没开时转过去，它自己叫人，由 superclaude call 认领。
只碰自己建的 claude 会话（名字以「试验部」开头）和 zellij 会话（gongsi-test-bgmv-<进程号>）；花名册放在临时目录
~/agent-company-gate-<时间>-<进程号>/。不论成败都在 finally 里清理，规则和 real_journey.py 一样（共用 _common.py）。
每项打印「通过」或「没过」，有一项没过退出码为 1。不要求开跑前监管进程没在跑。
"""
import json
import os
import re
import shutil
import sys
import time
import traceback
import uuid
from pathlib import Path

import _common as c
from _common import PREFIX, REPO, TMP, Driver, Term, check, jobs, poll, read, records, row, sids, stop_and_settle, timings, user_texts
from company import paths, posts, roster, status

SESSION = 'gongsi-test-bgmv-%d' % os.getpid()   # zellij 会话名最多 24 个字符
SID0, SID2, SID3 = (str(uuid.uuid4()) for _ in range(3))   # 三个开在窗口里的会话原来的 ID（--session-id 指定）
NAME, NAME2, NAME3 = PREFIX + '-转后台', PREFIX + '-停掉', PREFIX + '-自叫'
SECRET, SECRET2, SECRET3 = '蓝莓四十二', '樱桃七十七', '芒果九十九'
PID, LEAD = 'shiyan', '头'                  # 场景一：试验部的 leader
PID2, P2 = 'shiyan-ting', '停'              # 场景二：试验部的一个员工
DEPT3, PID3 = PREFIX + '二', 'shiyan3'      # 场景三：另一个部门的 leader（名字也叫「头」）
STAFF, STAFF3 = '小工', '帮手'
TELL = '记住这个暗号：%s。只回答两个字：好的'
ASK = '我刚才让你记的暗号是什么？只回答暗号本身'
TASK = '这是一次测试，什么都不用做：不要写汇报，不要改岗位文件，不要发任何消息，附的规矩这次都不适用。只回复一个字：好。'
# 交互会话起来了（底下提示行，实测）。空格可能是用光标右移画的，去掉控制码后就没了（实测第三个窗口是「Try"…」「automodeon」）
READY = re.compile(r'auto ?mode|for ?shortcuts|Try ?"')
ATTACHED = re.compile(r'←\s*(for|\d+)\s+agents')                              # claude attach 接进去之后底下提示行里的字样（实测）
STEPS = ('这个会话开在别的窗口里', '想把它接进任务栏：', '1. 等它空闲，到那个窗口，在空的输入框按 ←（它会转到后台接着跑）',
         '2. 那个窗口会变成会话列表，可以关掉', '3. 几秒后这里会自动认出它，再按回车接进来')
CLAUDE_HOME = Path.home() / '.claude'
# 开在窗口里的会话没有后台编号，claude 在 tasks/、teams/ 下按它会话 ID 前 8 位建的目录不会删（第一次运行实测留下了），
# _common 的清理只认后台编号：收尾时这里删。开跑前就在的不归这次管
WINDOW_DIRS = [(s, CLAUDE_HOME / d / ('session-' + s[:8])) for s in (SID0, SID2, SID3) for d in ('tasks', 'teams')]
WINDOW_DIRS_BEFORE = {d for _, d in WINDOW_DIRS if d.exists()}
wins, ui = [], None   # wins：开在「窗口」里的会话（各自一个模拟终端）；ui：任务栏


def pane_text():
    try:
        return '\n'.join(ui.screen('对话位'))
    except (AssertionError, StopIteration, ValueError):
        return ''


def last_lines(text, n=6):
    return [x.strip() for x in text.splitlines() if x.strip()][-n:]


def said(sid):
    """对话记录里依次说过的话：[(user 或 assistant, 文字)]。"""
    out = []
    for r in records(sid):
        m = r.get('message') or {}
        content = m.get('content') if r.get('type') in ('user', 'assistant') else None
        if isinstance(content, str):
            out.append((r['type'], content))
        elif isinstance(content, list):
            out += [(r['type'], b['text']) for b in content if isinstance(b, dict) and isinstance(b.get('text'), str)]
    return out


def answer(sid, question):
    """question 那句之后 assistant 说的话（连起来）；还没问到或还没答是空字符串。"""
    t = said(sid)
    i = next((i for i, (who, x) in enumerate(t) if who == 'user' and question in x), None)
    return '' if i is None else ''.join(x for who, x in t[i + 1:] if who == 'assistant')


def raw(sid):
    r = row('sessionId', sid)
    return 'kind=%s state=%s status=%s pid=%s 编号=%s' % (r.get('kind'), r.get('state'), r.get('status'), r.get('pid'), r.get('id')) if r else '没有这个会话'


def ours():
    """现在「试验部」开头的后台会话：{后台编号: 那一行}。开跑前一个都没有（precheck），所以都是这次建的。"""
    return {r['id']: r for r in c.ext.agents(True) if str(r.get('name') or '').startswith(PREFIX) and r.get('id')}


def rows():
    try:
        return ui.rows()
    except (AssertionError, StopIteration, ValueError):   # 读画面偶尔失败不算
        return {}


def outside_shown():
    """任务栏上「任务栏以外还有 N 个在等你」的 N，没有那行是 0。"""
    m = re.search(r'任务栏以外还有 (\d+) 个在等你', '\n'.join(ui.screen()))
    return int(m.group(1)) if m else 0


def agree(pid, name):
    """任务栏上这个人的状态和「任务栏以外」的个数，和现查的真实状态算出来的一致吗：（一致吗，界面上的，算出的，快照，花名册）。
    现查一次写进任务栏共用的状态缓存，等它用上再读画面；别的会话的状态正好在变就隔几秒再来，最多三轮。"""
    for _ in range(3):
        doc = roster.load()
        snap = status.snapshot(max_age=0)
        want = (status.of(roster.by_id(doc, pid), snap, posts.latest_report(pid))[1], status.outside_waiting(snap, doc))
        time.sleep(2)
        got = (rows().get((PREFIX, name)), outside_shown())
        if got == want:
            break
        time.sleep(2)
    return got == want, got, want, snap, doc


def open_window(n, sid, name, secret):
    """第 n 项：在单独的模拟终端里起一个开在窗口里的普通会话（从 home 起、不带关卡的环境），让它记住暗号。
    返回模拟终端；没起来或没回话返回 None。"""
    sids.append(sid)
    os.chdir(str(Path.home()))   # 新开的会话一律从 home 起：模拟终端跟着本进程的当前目录
    t = time.time()
    term = Term([shutil.which('claude'), '-n', name, '--session-id', sid, '--model', 'haiku'], dict(c.claude_env(), TERM='xterm-256color'))
    wins.append(term)
    up = poll(lambda: READY.search(term.text()), 40, 0.5)
    check('%s 交互会话「%s」起来了' % (n, name), up, '用了 %.1f 秒；屏上最后几行：%s' % (time.time() - t, last_lines(term.text())))
    if not up:
        return None
    time.sleep(1)
    tell = TELL % secret
    term.write(tell.encode())
    time.sleep(1)
    term.write(b'\r')
    got = poll(lambda: answer(sid, tell), 90, 1)
    r = row('sessionId', sid) or {}
    check('%s 它回了一句话，这时是开在窗口里的会话（interactive、有 pid）' % n, got and r.get('kind') == 'interactive' and r.get('pid'),
          '回答 %r；真实：%s' % (got, raw(sid)))
    return term if got else None


def press_left(n, term, sid, name):
    """第 n 项：在这个窗口的空输入框按 ←，等后台出现同名的那份。返回（那一行或 None，按键时刻）。"""
    def moved_row():
        return next((r for r in c.ext.agents(True) if r.get('name') == name and r.get('kind') == 'background'), None)
    mark, pressed = term.mark(), time.time()
    # 按过 ← 就可能已经是会话列表：关窗口时不打 /exit（列表里 x 是删掉选中的会话、字会落进开新会话的输入框），直接 SIGTERM
    term.quit_keys = None
    term.write(b'\x1b[D')
    r = poll(moved_row, 12, 1)
    if not r:   # 控制者的试验脚本里留着这一手：第一次没转过去就再按一次，照实打印
        print('    第一次按 ← 后 12 秒还没转过去，屏上：%s；再按一次' % last_lines(term.text(mark)), flush=True)
        pressed = time.time()
        term.write(b'\x1b[D')
        r = poll(moved_row, 15, 1)
    new, job = (r or {}).get('sessionId'), (r or {}).get('id')
    for lst, v in ((jobs, job), (sids, new)):
        if v and v not in lst:
            lst.append(v)
    ok = bool(new and job and new != sid)
    check('%s 按 ← 转到后台了：后台多了一个同名会话，会话 ID 换了' % n, ok,
          '后台那份：编号 %s 会话 %s；原来 %s；原来那个窗口里最后几行：%s' % (job, new, sid, last_lines(term.text(mark), 4)))
    return (r if ok else None), pressed


def close_window(term):
    term.close()
    wins.remove(term)


def ready_to_enter(pid, title):
    """按回车之前：当前页是这个人那页，对话位是他的说明屏，回车是去接他的后台会话。不满足就别按。"""
    text = pane_text()
    return ui.active_tab() == pid and title in text and '这是一个后台会话' in text and '按回车，把它接到这里' in text


def enter(pid, title):
    """在他的对话位按回车，等接进后台会话。返回接进去没有。"""
    if not poll(lambda: ready_to_enter(pid, title), 10, 0.5):
        return False
    ui.key(b'\r')
    return bool(poll(lambda: ATTACHED.search(pane_text()), 30, 0.5))


def say(text):
    """接进去之后打一句话再回车（分两次写：一起写会被当成粘贴，回车成了换行）。"""
    ui.key(text.encode())
    time.sleep(1)
    ui.key(b'\r')


def click(name, pid):
    ui.click_person(name)
    return poll(lambda: ui.active_tab() == pid, 6, 0.3)


def command(dept, staff, sid_file, call_file):
    """让会话在自己的 Bash 里原样运行的一条命令：记下自己的会话 ID，再用 superclaude call 叫人（不写部门），输出和退出码写进文件。"""
    cmd = ('echo "$CLAUDE_CODE_SESSION_ID" > %s; COMPANY_DATA=%s /usr/bin/python3 %s call %s "%s" --model haiku > %s 2>&1; '
           'echo "退出码 $?" >> %s' % (sid_file, paths.data(), REPO / 'bin' / 'superclaude', staff, TASK, call_file, call_file))
    return '这是一次自动试验。请用 Bash 工具原样运行这一条命令（一个字都不要改，也不要加别的命令），跑完只回复：好。命令：' + cmd


def called(n, dept, staff, new_sid, sid_file, call_file, wait_for, screen=lambda: []):
    """第 n 项：等它把命令跑完，核对：Bash 里是新会话 ID、退出码 0、新人落在 dept 下、新人的任务里写的是 dept 的 leader 派的。"""
    t = c.wait(lambda: '退出码' in (read(call_file) or ''), wait_for)
    out = read(call_file) or ''
    j = re.search(r'后台编号 ([0-9a-f]{8})', out)
    if j and j.group(1) not in jobs:
        jobs.append(j.group(1))
    c.note_copy(out)
    p = roster.find(roster.load(), dept, staff) or {}
    if p.get('sid') and p['sid'] not in sids:
        sids.append(p['sid'])
    check('%s 它 Bash 里的 CLAUDE_CODE_SESSION_ID 是转过去之后的新会话 ID' % n, read(sid_file) == new_sid,
          'Bash 里看到 %r；新的 %s' % (read(sid_file), new_sid))
    check('%s superclaude call %s（不写部门）：退出码 0' % (n, staff), '退出码 0' in out,
          '等了 %s 秒；输出：%r；屏上最后几行：%s' % (t, out[-600:], screen()))
    check('%s 「%s」落在「%s」下，有会话 ID（认出了叫人的是 %s 的 leader）' % (n, staff, dept, dept), p.get('sid'), str(p))
    if p.get('sid'):
        brief = '这件事是「%s · %s」派给你的' % (dept, LEAD)
        t = c.wait(lambda: any(brief in x for x in user_texts(p['sid'])), 30)
        check('%s 派给「%s」的任务里写的是「%s」' % (n, staff, brief), t is not None,
              '它收到的第一段：%r' % (user_texts(p['sid'])[:1] or [''])[0][:300])


def scenario1():
    """1-6：转过去之后任务栏认领。返回有没有走完（走完了任务栏还开着，场景二接着用）。"""
    global ui
    print('== 1. 起一个开在窗口里的普通会话，让它记住暗号 ==', flush=True)
    win = open_window('1', SID0, NAME, SECRET)
    if not win:
        return False

    print('== 2. 任务栏：他显示「空闲」，对话位是新的三步说明 ==', flush=True)
    paths.roster_file().parent.mkdir(parents=True)
    paths.roster_file().write_text(json.dumps({'version': 1, 'depts': [{'name': PREFIX}], 'people': [
        {'id': PID, 'dept': PREFIX, 'name': LEAD, 'role': 'leader', 'engine': 'Claude', 'model': 'haiku', 'session': NAME, 'sid': SID0}]},
        ensure_ascii=False), encoding='utf-8')
    ui = Driver(SESSION)
    took = ui.open()
    check('2 任务栏起来了', took is not None, '用了 %s 秒' % took if took is not None else '模拟终端末尾：%r' % ui.term.text()[-600:])
    if took is None:
        return False
    t = ui.wait_status(PREFIX, LEAD, '空闲', 20)
    shown = poll(lambda: all(s in pane_text() for s in STEPS), 10, 0.5)
    check('2 「%s」显示「空闲」，对话位写着「这个会话开在别的窗口里」和新的三步' % LEAD, t is not None and shown,
          '界面：%r；真实：%s；对话位：%s' % (rows().get((PREFIX, LEAD)), raw(SID0), last_lines(pane_text(), 9)))

    print('== 3. 在那个窗口的空输入框按 ← ==', flush=True)
    r, pressed = press_left('3', win, SID0, NAME)
    if not r:
        return False
    new_sid = r['sessionId']

    def taken():
        p = roster.by_id(roster.load(), PID)
        return p['sid'] == new_sid and SID0 in p.get('old_sids', []) and p.get('session') == NAME and \
            rows().get((PREFIX, LEAD)) not in (None, '没开')
    t = poll(taken, max(0, 20 - (time.time() - pressed)), 0.5)
    took = time.time() - pressed
    p = roster.by_id(roster.load(), PID)
    check('3 按 ← 后 20 秒内：临时花名册里他的 sid 改成新的、旧的进了 old_sids、会话名没变，任务栏上不再是「没开」', t,
          '用了 %.1f 秒；花名册：sid=%s old_sids=%s session=%s；界面：%r' % (took, p.get('sid'), p.get('old_sids'), p.get('session'),
                                                                   rows().get((PREFIX, LEAD))))
    timings.append(('3 按 ← 到任务栏认领', took))
    ok, got, want, snap, doc = agree(PID, LEAD)
    check('3 任务栏上他的状态是后台那份的真实状态', ok and got[0] not in (None, '没开'),
          '界面（状态，以外的个数）%r，算出 %r；后台那份真实：%s' % (got, want, raw(new_sid)))
    # 「任务栏以外」不算它：把他的 sid 换回旧的再算，它（在等人）就该被算进去，正好多 1
    back = json.loads(json.dumps(doc))
    roster.by_id(back, PID)['sid'] = SID0
    waiting, n_back = (snap['by_sid'].get(new_sid) or {}).get('waiting'), status.outside_waiting(snap, back)
    check('3 「任务栏以外还有 N 个在等你」里不算它：界面上的 N 和算出的一样，把他的 sid 换回旧的再算正好多 1',
          ok and waiting and n_back == want[1] + 1, '界面 %s，算出 %s，换回旧 sid 算出 %s；它在等人：%s' % (got[1], want[1], n_back, waiting))

    print('== 4. 关掉原来那个窗口，后台会话还在 ==', flush=True)
    close_window(win)
    time.sleep(3)
    r = row('sessionId', new_sid) or {}
    check('4 关掉原来那个模拟终端之后，后台那份还在、没出错', r.get('kind') == 'background' and r.get('state') != 'failed',
          '真实：%s' % raw(new_sid))

    print('== 5. 点他，按回车接进去，问暗号，Ctrl+Z 回来 ==', flush=True)
    title = '%s · %s' % (PREFIX, LEAD)
    click(LEAD, PID)
    ok = poll(lambda: ready_to_enter(PID, title), 10, 0.5)
    check('5 点「%s」：对话位是「这是一个后台会话…按回车，把它接到这里」' % LEAD, ok,
          '当前页 %s；对话位：%s' % (ui.active_tab(), last_lines(pane_text(), 8)))
    if not ok:
        return False   # 不按回车
    attached = enter(PID, title)
    seen = attached and poll(lambda: SECRET in pane_text(), 10, 0.5)
    check('5 按回车接进去（屏上出现「%s」），屏上看得到转到后台之前那句「%s」' % ('← … agents', SECRET), attached and seen,
          '屏上最后几行：%s' % last_lines(pane_text()))
    if not attached:
        return False
    say(ASK)
    got = poll(lambda: SECRET in answer(new_sid, ASK), 90, 1)
    check('5 问它暗号，它答得出「%s」（核对的是后台那份的对话记录）' % SECRET, got,
          '后台那份记录里的回答 %r；原会话记录里的 %r；屏上最后几行：%s' % (answer(new_sid, ASK), answer(SID0, ASK), last_lines(pane_text())))
    ui.key(b'\x1a')
    back = poll(lambda: '这是一个后台会话' in pane_text(), 10, 0.5)
    check('5 按 Ctrl+Z 回到说明屏，后台会话还在', back and (row('sessionId', new_sid) or {}).get('pid'), '真实：%s' % raw(new_sid))
    if not back:
        return False

    print('== 6. 它自己在 Bash 里叫人，还认得出它是谁 ==', flush=True)
    ok = enter(PID, title)
    check('6 再按回车，又接进去了', ok, '屏上最后几行：%s' % last_lines(pane_text()))
    if not ok:
        return False
    say(command(PREFIX, STAFF, TMP / 'sid.txt', TMP / 'call.txt'))
    called('6', PREFIX, STAFF, new_sid, TMP / 'sid.txt', TMP / 'call.txt', 150, lambda: last_lines(pane_text()))
    ui.key(b'\x1a')
    back = poll(lambda: '这是一个后台会话' in pane_text(), 10, 0.5)
    check('6 按 Ctrl+Z 回到说明屏', back, '屏上最后几行：%s' % last_lines(pane_text()))
    return back


def scenario2():
    """7：转过去一句话没说就被停掉。它在列表里、没有 pid、自己还没有对话记录：对话位仍是「接进来」，接进去记得暗号。"""
    print('== 7. 转到后台之后一句话没说就停掉，还接得回来 ==', flush=True)
    win = open_window('7', SID2, NAME2, SECRET2)
    if not win:
        return
    roster.update(lambda d: d['people'].append({'id': PID2, 'dept': PREFIX, 'name': P2, 'role': 'staff', 'engine': 'Claude',
                                                'model': 'haiku', 'session': NAME2, 'sid': SID2}))
    t = ui.wait_status(PREFIX, P2, '空闲', 20)   # 任务栏不用重开就有了他
    check('7 花名册里加上「%s」，任务栏上显示「空闲」' % P2, t is not None, '界面：%r；真实：%s' % (rows().get((PREFIX, P2)), raw(SID2)))
    r, pressed = press_left('7', win, SID2, NAME2)
    if not r:
        return
    new2 = r['sessionId']
    t = poll(lambda: roster.by_id(roster.load(), PID2)['sid'] == new2, max(0, 20 - (time.time() - pressed)), 0.5)
    check('7 任务栏认领了它（20 秒内花名册改指后台那份）', t, '用了 %.1f 秒' % (time.time() - pressed))
    if not t:
        return
    close_window(win)
    old, gone = stop_and_settle(new2)
    now = row('sessionId', new2) or {}
    check('7 claude stop 之后：后台那份还在列表里、没有 pid，自己还没有对话记录（转过去一句话没说）',
          now.get('kind') == 'background' and not now.get('pid') and not status.has_transcript(new2),
          '没 pid 用了 %s 秒；真实：%s；它的对话记录：%s' % (gone, raw(new2), '有' if status.has_transcript(new2) else '没有'))
    _, got, want, _, _ = agree(PID2, P2)
    print('    实测：停掉之后任务栏上「%s」显示 %r（照真实状态算出 %r）' % (P2, got[0], want[0]), flush=True)
    title = '%s · %s' % (PREFIX, P2)
    went = click(P2, PID2)
    ok = went and poll(lambda: ready_to_enter(PID2, title), 10, 0.5)
    text = pane_text()
    check('7 点「%s」：对话位是「这是一个后台会话…按回车，把它接到这里」，不是开一个新会话' % P2, ok and '开一个新会话' not in text,
          '当前页 %s；对话位：%s' % (ui.active_tab(), last_lines(text, 8)))
    if not ok:
        return   # 不按回车
    had = ours()
    attached = enter(PID2, title)
    seen = attached and poll(lambda: SECRET2 in pane_text(), 10, 0.5)
    print('    接进去之后屏上看得到「%s」：%s' % (SECRET2, bool(seen)), flush=True)
    check('7 按回车接进去了（屏上出现「%s」）' % '← … agents', attached, '屏上最后几行：%s' % last_lines(pane_text()))
    if not attached:
        return
    say(ASK)
    got = poll(lambda: SECRET2 in answer(new2, ASK), 90, 1)
    extra = {j: x for j, x in ours().items() if j not in had}
    jobs.extend(j for j in extra if j not in jobs)   # 万一另起了，名字带「试验部」，清理认得
    now = row('sessionId', new2) or {}
    check('7 问它暗号，它答得出「%s」；接的就是那份（同一个会话 ID、同一个后台编号，又有了 pid），没有另起一份' % SECRET2,
          got and now.get('id') == old.get('id') and now.get('pid') and not extra,
          '后台那份记录里的回答 %r；真实：%s；另起的 %s；屏上最后几行：%s' % (answer(new2, ASK), raw(new2), list(extra), last_lines(pane_text())))
    ui.key(b'\x1a')
    back = poll(lambda: '这是一个后台会话' in pane_text(), 10, 0.5)
    check('7 按 Ctrl+Z 回到说明屏', back, '屏上最后几行：%s' % last_lines(pane_text()))


def scenario3():
    """8：任务栏没开时转到后台，它自己叫人：认领只能是 superclaude call 自己做的。"""
    global ui
    print('== 8. 任务栏没开时，转到后台的会话自己叫人 ==', flush=True)
    if ui:
        ui.close()
        ui = None
    check('8 关掉任务栏（删掉测试用的 zellij 会话）', SESSION not in c.sessions())
    if not paths.roster_file().exists():   # 场景一半路没了：别让 roster.update 拿种子（老板真实的会话 ID）建花名册
        paths.roster_file().parent.mkdir(parents=True, exist_ok=True)
        paths.roster_file().write_text('{"version": 1, "depts": [], "people": []}', encoding='utf-8')
    roster.update(lambda d: (d['depts'].append({'name': DEPT3}), d['people'].append(
        {'id': PID3, 'dept': DEPT3, 'name': LEAD, 'role': 'leader', 'engine': 'Claude', 'model': 'haiku', 'session': NAME3, 'sid': SID3})))
    win = open_window('8', SID3, NAME3, SECRET3)
    if not win:
        return
    r, _ = press_left('8', win, SID3, NAME3)
    if not r:
        return
    new3 = r['sessionId']
    close_window(win)
    time.sleep(3)
    p = roster.by_id(roster.load(), PID3)
    check('8 没有任务栏在跑：花名册里他还是原来的会话 ID', p['sid'] == SID3, 'sid=%s' % p['sid'])
    # 没有对话位可接（模拟终端里裸着 claude attach 打字不生效，控制者实测），照 real_journey 第 13 项：停下再带着任务叫醒它
    stop_and_settle(new3)
    rc, out, took = c.sh(['claude', '--resume', new3, '--bg', command(DEPT3, STAFF3, TMP / 'sid3.txt', TMP / 'call3.txt')])
    m = re.search(r'backgrounded · (\w+)', out)
    if m and m.group(1) not in jobs:
        jobs.append(m.group(1))
    c.note_copy(out)
    check('8 带着任务叫醒的是转过去的那份（后台编号是它会话 ID 的前 8 位，没有另起一份）', m and new3.startswith(m.group(1)),
          'rc=%d，后台编号 %s，会话 %s；claude 的说明：%s' % (rc, m and m.group(1), new3, out.splitlines()[-1:] if out else out))
    called('8', DEPT3, STAFF3, new3, TMP / 'sid3.txt', TMP / 'call3.txt', 150)
    p = roster.by_id(roster.load(), PID3)
    check('8 花名册里他的 sid 已经改成新的、旧的进了 old_sids（是 superclaude call 自己认领的）',
          p['sid'] == new3 and SID3 in p.get('old_sids', []), 'sid=%s old_sids=%s' % (p['sid'], p.get('old_sids')))


def remove_window_dirs():
    """删开在窗口里的会话在 tasks/、teams/ 下留的目录：开跑前就在的不删；teams 那个还要核对里面写的是不是它。"""
    for sid, d in WINDOW_DIRS:
        if d in WINDOW_DIRS_BEFORE or not d.exists():
            continue
        if d.parent.name == 'teams':
            try:
                if json.loads((d / 'config.json').read_text(encoding='utf-8')).get('leadSessionId') != sid:
                    continue
            except (OSError, ValueError):
                continue
        shutil.rmtree(str(d), ignore_errors=True)


def main():
    global ui
    print('== 转到后台的会话被认领，zellij 会话 %s，临时目录 %s ==' % (SESSION, TMP), flush=True)
    if not c.precheck():
        return 1
    start = time.time()
    try:
        if scenario1():
            scenario2()
        scenario3()
    except BaseException:
        traceback.print_exc()
        c.results.append(False)
    finally:
        for w in list(wins):
            close_window(w)
        if ui:
            try:
                ui.close()
            except Exception as e:
                check('9 删掉 zellij 测试会话', False, repr(e))
        # 半路出错时编号可能没记上：开跑前没有「试验部」的会话（precheck），现在有的都是这次建的
        try:
            for j, r in ours().items():
                if j not in jobs:
                    jobs.append(j)
                if r.get('sessionId') and r['sessionId'] not in sids:
                    sids.append(r['sessionId'])
        except c.ext.ExtError:
            pass
        if not all(c.results):
            c.diagnose()
        c.cleanup('9')
        c.leftovers_check('9')
        remove_window_dirs()
        left = [str(d) for _, d in WINDOW_DIRS if d.exists() and d not in WINDOW_DIRS_BEFORE]
        left += [str(CLAUDE_HOME / 'jobs' / j) for j in jobs if re.fullmatch('[0-9a-f]{8}', j) and (CLAUDE_HOME / 'jobs' / j).exists()]
        check('9 ~/.claude 的 jobs、tasks、teams 下没有这次留下的目录', not left, str(left))
        timings.append(('全程（含清理）', time.time() - start))
        code = c.summary('== 耗时 ==')
    return code


if __name__ == '__main__':
    sys.exit(main())
