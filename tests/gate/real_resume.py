#!/usr/bin/python3
"""真实关卡：续接。用真的 claude（全用 haiku）验卡在额度上的后台会话能被 `superclaude 续接` 叫醒。
手动运行，会花一点额度，几分钟。

    cd ~/agent-company && /usr/bin/python3 tests/gate/real_resume.py

拿不到真的到限：往试验部会话的对话记录末尾追加一条软到限记录（usageLimitNote=wrap_up），只对自己建的、名字以「试验部」开头的会话这么做。
跑 `续接` 的子进程带 COMPANY_DATA=临时目录、COMPANY_USAGE=临时额度文件；每次跑之前断言数据目录在临时目录里，
这样花名册里只有试验部那一个人，碰不到老板的真会话。
四轮：1 已停的会话 + 手动续接；2 在跑空闲的会话 + --auto（先停后叫，pid 变）；3 额度没恢复时不叫；
4 有人接着的会话（模拟终端里开一个 `claude attach`，等于他那一页开着）：窗口没翻篇不动它，翻篇后先停后叫、会话 ID 不变。
每项打印「通过」或「没过」，有一项没过退出码为 1。
"""
import fcntl
import json
import os
import pty
import re
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone

from _common import (PREFIX, REPO, TMP, check, cleanup, diagnose, idle, jobs, note_copy, precheck, records, results, row, sh, sids,
                     stop_and_settle, summary, timings, wait)
from company import paths, roster

PID, NAME = 'shiyan', PREFIX + '-续接'
MARK = 'superclaude 自动续接'
USAGE = TMP / 'usage.json'
LIMIT_TEXT = '[Usage limit reached; a short grace allowance remains, then this turn is cut off without warning.]'


def resume(*args):
    """跑 `superclaude 续接`。先断言数据目录在关卡的临时目录里：花名册里只有试验部的人，绝不会动到真会话。"""
    data = paths.data().resolve()
    assert str(data).startswith(str(TMP.resolve()) + os.sep) and os.environ['COMPANY_DATA'] == str(paths.data()), data
    env = dict(os.environ, COMPANY_DATA=str(data), COMPANY_USAGE=str(USAGE))
    t = time.time()
    before = log_size()
    r = subprocess.run([str(REPO / 'bin' / 'superclaude'), '续接'] + list(args), capture_output=True, text=True, timeout=300,
                       cwd=os.path.expanduser('~'), env=env)
    out = (r.stdout + r.stderr).strip()
    timings.append(('续接 %s' % ' '.join(args), time.time() - t))
    print('    ' + out.replace('\n', '\n    '), flush=True)
    note_copy(out + '\n' + log_since(before))   # 万一另起了一份：记下来，清理才找得到
    return r.returncode, out


def log_size():
    try:
        return (paths.cache_dir() / 'resume.log').stat().st_size
    except OSError:
        return 0


def log_since(n):
    try:
        return (paths.cache_dir() / 'resume.log').read_bytes()[n:].decode('utf-8', 'replace')
    except OSError:
        return ''


def usage(five, week, reset):
    USAGE.write_text(json.dumps({'rate_limits': {'five_hour': {'used_percentage': five, 'resets_at': reset},
                                                 'seven_day': {'used_percentage': week, 'resets_at': reset + 86400}}}), encoding='utf-8')
    os.utime(str(USAGE), None)


def said(sid, start=0):
    out = []
    for r in records(sid)[start:]:
        c = (r.get('message') or {}).get('content') if r.get('type') == 'assistant' else None
        if isinstance(c, str):
            out.append(c)
        elif isinstance(c, list):
            out += [b.get('text') or '' for b in c if isinstance(b, dict) and b.get('type') == 'text']
    return ''.join(out).strip()


def inject(sid):
    """往对话记录末尾追加一条软到限记录，返回（它的 uuid，追加后的记录条数）。"""
    f = next(paths.projects_dir().glob('*/%s.jsonl' % sid))
    last = next((r['uuid'] for r in reversed(records(sid)) if r.get('uuid')), None)
    u = str(uuid.uuid4())
    rec = {'type': 'user', 'isMeta': True, 'usageLimitNote': 'wrap_up', 'uuid': u, 'parentUuid': last, 'sessionId': sid,
           'timestamp': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z',
           'message': {'role': 'user', 'content': LIMIT_TEXT}}
    with open(str(f), 'a', encoding='utf-8') as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
    return u, len(records(sid))


def woke_after(sid, u):
    """注入那条之后有没有一条用户记录含续接标记。"""
    recs = records(sid)
    i = next((n for n, r in enumerate(recs) if r.get('uuid') == u), None)
    return i is not None and any(MARK in json.dumps(r.get('message'), ensure_ascii=False) for r in recs[i + 1:] if r.get('type') == 'user')


def attach_client(job):
    """在模拟终端里起一个 `claude attach <job>`，返回它的进程号。输出由后台线程一直读走（不读，两边会互相等住）。"""
    pid, fd = pty.fork()
    if pid == 0:
        try:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 120, 0, 0))
            os.execvp('claude', ['claude', 'attach', job])
        finally:
            os._exit(127)

    def drain():
        while True:
            try:
                if not os.read(fd, 65536):
                    return
            except OSError:
                return
    threading.Thread(target=drain, daemon=True).start()
    return pid


def gone(pid):
    try:
        return os.waitpid(pid, os.WNOHANG)[0] == pid
    except ChildProcessError:
        return True


def verify_wake(n, sid, u, count, out, rc, log_from=0):
    if out is None:   # --auto 不打印，看续接日志
        out = log_since(log_from)   # 只看这一轮新写的日志
        check('%s 退出码 0，续接日志里有「叫醒了」、没有「另起」' % n, rc == 0 and '叫醒了' in out and '另起' not in out, 'rc=%d，日志 %r' % (rc, out[-120:]))
    else:
        check('%s 退出码 0，输出含「叫醒了」' % n, rc == 0 and '叫醒了' in out, 'rc=%d' % rc)
    t = wait(lambda: woke_after(sid, u), 90)
    check('%s 90 秒内对话记录里注入那条之后有含「%s」的用户记录' % (n, MARK), t is not None, '用了 %s 秒' % t)
    t = wait(lambda: said(sid, count) and idle(sid), 90)
    check('%s 会话回了话' % n, t is not None, '用了 %s 秒，回答 %r' % (t, said(sid, count)[:100]))
    from company import ext
    named = [r for r in ext.agents(True) if r.get('name') == NAME]
    check('%s 后台会话列表里名为「%s」的只有一行，会话 ID 没变' % (n, NAME), len(named) == 1 and named[0].get('sessionId') == sid,
          str([(r.get('id'), r.get('sessionId')) for r in named]))


def flow():
    paths.roster_file().parent.mkdir(parents=True)
    paths.roster_file().write_text(json.dumps({'version': 1, 'depts': [{'name': PREFIX}], 'people': [
        {'id': PID, 'dept': PREFIX, 'name': '续接', 'role': 'leader', 'engine': 'Claude', 'model': 'haiku'}]},
        ensure_ascii=False), encoding='utf-8')

    print('== 0. 准备 ==', flush=True)
    rc, out, took = sh(['claude', '--bg', '--name', NAME, '--model', 'haiku', '只回复：好'])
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
    t = wait(lambda: '好' in said(sid) and idle(sid), 90)
    check('0 会话答了「好」并空闲', t is not None, '用了 %s 秒，回答 %r' % (t, said(sid)[:100]))
    if t is None:
        return
    roster.update(lambda d: roster.set_session(d, PID, NAME, sid))
    usage(5, 18, time.time() + 3 * 3600)
    rc, out = resume('--list')   # 让 since 落在注入之前
    check('0 注入之前 --list 没有卡着的会话', rc == 0 and '没有卡在额度上的会话' in out, out)
    time.sleep(2)

    print('== 1. 已停的会话 + 手动续接 ==', flush=True)
    stop_and_settle(sid)
    u, count = inject(sid)
    rc, out = resume('--list')
    check('1 --list 列出「%s · 续接」' % PREFIX, rc == 0 and '「%s · 续接」：到限于' % PREFIX in out, out)
    rc, out = resume()
    verify_wake('1', sid, u, count, out, rc)
    rc, out = resume('--list')
    check('1 之后 --list 输出「没有卡在额度上的会话。」', rc == 0 and '没有卡在额度上的会话。' in out, out)

    print('== 2. 在跑空闲的会话 + 自动续接 ==', flush=True)
    # 第 1 轮续接的回答常以问句收尾，会话会处在 state=blocked；续接照叫（只有 busy / waiting 不叫）
    print('    第 2 轮前会话状态：state=%s status=%s' % ((row('sessionId', sid) or {}).get('state'), (row('sessionId', sid) or {}).get('status')), flush=True)
    pid0 = (row('sessionId', sid) or {}).get('pid')
    u, count = inject(sid)
    usage(5, 18, time.time() + 3 * 3600)
    mark = log_size()
    rc, out = resume('--auto')
    check('2 --auto 什么也不打印', out == '', repr(out))
    verify_wake('2', sid, u, count, None, rc, mark)
    pid1 = (row('sessionId', sid) or {}).get('pid')
    check('2 会话的 pid 变了（先停后叫）', pid0 and pid1 and pid0 != pid1, 'pid %s -> %s' % (pid0, pid1))
    rc, out = resume('--list')
    check('2 之后 --list 输出「没有卡在额度上的会话。」', rc == 0 and '没有卡在额度上的会话。' in out, out)

    print('== 3. 额度没恢复时不叫 ==', flush=True)
    t = wait(lambda: idle(sid), 60)
    check('3 会话空闲（不是因为在忙才没叫）', t is not None)
    u, count = inject(sid)
    usage(100, 18, time.time() + 3600)
    mark = log_size()
    rc, out = resume('--auto')
    time.sleep(5)
    check('3 --auto 退出码 0、什么也不打印、日志没新增', rc == 0 and out == '' and log_size() == mark, 'rc=%d，输出 %r，日志 %d -> %d' % (rc, out, mark, log_size()))
    check('3 对话记录行数不变（没叫）', len(records(sid)) == count, '%d -> %d' % (count, len(records(sid))))
    rc, out = resume('--list')
    check('3 --list 仍列出它', rc == 0 and '「%s · 续接」' % PREFIX in out, out)

    print('== 4. 有人接着的会话 + 自动续接 ==', flush=True)
    from company import ext
    job = (row('sessionId', sid) or {}).get('id')
    client = attach_client(job)
    try:
        t = wait(lambda: ext.attached(job, NAME, sid) is True, 20)
        check('4 模拟终端里的 `claude attach %s` 接上了' % job, t is not None and not gone(client))
        time.sleep(5)   # 让它把界面画完
        pid0 = (row('sessionId', sid) or {}).get('pid')
        u, count = inject(sid)
        usage(5, 18, time.time() + 3 * 3600)   # 文件说没满，但它那个 5 小时窗口还没翻篇
        mark = log_size()
        rc, out = resume('--auto')
        time.sleep(5)
        check('4 窗口没翻篇：--auto 不动它（退出码 0、日志没新增、记录行数和 pid 不变、attach 还连着）',
              rc == 0 and out == '' and log_size() == mark and len(records(sid)) == count
              and (row('sessionId', sid) or {}).get('pid') == pid0 and not gone(client),
              'rc=%d，输出 %r，日志 %d -> %d' % (rc, out, mark, log_size()))
        usage(100, 18, time.time() - 1)        # 窗口翻篇了
        mark = log_size()
        rc, out = resume('--auto')
        verify_wake('4', sid, u, count, None, rc, mark)
        pid1 = (row('sessionId', sid) or {}).get('pid')
        check('4 会话的 pid 变了（先停后叫）', pid0 and pid1 and pid0 != pid1, 'pid %s -> %s' % (pid0, pid1))
        t = wait(lambda: gone(client), 20)
        print('    接着的那个 attach 客户端：%s' % ('会话一停自己退了（%s 秒）' % t if t is not None else '20 秒后还在'), flush=True)
    finally:
        if not gone(client):
            os.kill(client, signal.SIGTERM)
            wait(lambda: gone(client), 10)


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
        cleanup('5')
        code = summary('== 耗时 ==')
    return code


if __name__ == '__main__':
    sys.exit(main())
