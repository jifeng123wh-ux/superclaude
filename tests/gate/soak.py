#!/usr/bin/python3
"""持续运行：真 zellij + 假 claude（tests/fakes/claude）+ 临时数据目录，默认跑 3 分钟。手动运行，不花额度。

    cd ~/agent-company && /usr/bin/python3 tests/gate/soak.py [秒数，默认 180] [随机种子，默认 11]

按固定的随机种子反复：加人、改名、删人；让状态查询失败再恢复；把窗口缩小再放大；点人、点部门行和空行；
在对话位的说明屏上按 Ctrl+C、Ctrl+D；往汇报目录里写正常的、格式不对的、空的汇报；换假 claude 给出的会话状态。
结束时检查：标签页和花名册一致、每页左右两个窗格都活着、画面上没有 Traceback、claude agents 的调用次数、
任务栏都还在刷新、关掉之后进程退干净，打印这一组进程占的 CPU 和内存。
只建、只删 gongsi-test- 开头的 zellij 会话；数据在 ~/agent-company-gate-<时间>-<进程号>/，跑完删。
"""
import collections
import json
import os
import random
import shutil
import subprocess
import sys
import time
import traceback

import _common as c
from _common import REPO, TMP, Driver, check, parse_person, poll, summary
from company import posts, roster

SESSION = 'gongsi-test-soak-%d' % os.getpid()
FAKE = TMP / 'fake'
DEPTS = ('App 开发部', '数据专项组', 'ToB 业务部', '研究部')   # 有 leader 的部门才能加人
ROWS = ({'status': 'busy', 'pid': 1}, {'status': 'idle', 'pid': 1}, {'status': 'waiting', 'pid': 1},
        {'state': 'failed'}, {'state': 'done'})   # 假 claude 给某个人的会话状态，从这几种里挑
STEP_ERRORS_MAX = 3   # 脚本自己没做成的步骤（比如正赶上那页在关）最多容忍几个；多了说明画面或标签页常常不对劲
REPORTS = ('做完了\n结论：好了\n', '## 等验收。\n请看一眼\n', '卡住了\n缺权限\n', '随便写写，第一行不对\n', '', '﻿\n\n')


def agents_calls():
    f = FAKE / 'calls.jsonl'
    if not f.exists():
        return 0
    return sum(1 for x in f.read_text(encoding='utf-8').splitlines() if json.loads(x)['argv'][:2] == ['agents', '--json'])


def mine():
    """这次运行起的进程：环境变量里带着临时目录路径的那些。[(pid, %cpu, 内存 KB, CPU 时间, 命令)]"""
    env = subprocess.run(['ps', '-A', '-E', '-ww', '-o', 'pid=,command='], capture_output=True, text=True).stdout   # -E：带上环境变量
    pids = [x.split(None, 1)[0] for x in env.splitlines() if str(TMP) in x and x.split(None, 1)[0] != str(os.getpid())]
    if not pids:
        return []
    rows = subprocess.run(['ps', '-o', 'pid=,%cpu=,rss=,time=,args=', '-p', ','.join(pids)], capture_output=True, text=True).stdout
    return [tuple(x.split(None, 4)) for x in rows.splitlines() if x.strip() and not x.split(None, 4)[4].startswith('ps ')]


def cpu_seconds(t):
    """ps 的 time 列（[[时:]分:]秒.xx）换成秒。"""
    s = 0.0
    for part in t.split(':'):
        s = s * 60 + float(part)
    return s


class Soak:
    def __init__(self, ui, rnd):
        self.ui, self.rnd = ui, rnd
        self.added, self.removed, self.n, self.n_added = [], [], 0, 0
        self.done, self.errors = collections.Counter(), []

    def add(self):
        if len(self.added) >= 6:   # 别让标签页越来越多：够 6 个就删一个
            return self.remove()
        self.n += 1
        got = {}
        roster.update(lambda d: got.update(p=roster.add_staff(d, self.rnd.choice(DEPTS), '临时%d' % self.n)))
        self.added.append(got['p']['id'])
        self.n_added += 1

    def rename(self):
        if self.added:
            pid = self.rnd.choice(self.added)
            self.n += 1
            roster.update(lambda d: roster.by_id(d, pid).update(name='改名%d' % self.n))

    def remove(self):
        if self.added:
            pid = self.added.pop(self.rnd.randrange(len(self.added)))
            roster.update(lambda d: d.update(people=[p for p in d['people'] if p['id'] != pid]))
            self.removed.append(pid)

    def fail(self):   # 状态查询失败、恢复，来回切
        f = FAKE / 'agents_rc'
        if f.exists():
            f.unlink()
        else:
            f.write_text('1', encoding='utf-8')

    def resize(self):
        self.ui.resize(self.rnd.randint(40, 100), self.rnd.randint(6, 20))
        time.sleep(self.rnd.uniform(0.5, 2))
        self.ui.resize(150, 46)

    def click(self):
        lines = self.ui.screen()
        kinds = collections.defaultdict(list)
        for i, line in enumerate(lines):
            if parse_person(line):
                kinds['人'].append(i)
            elif not line.strip():
                kinds['空行'].append(i)
            elif 0 < i < len(lines) - 4 and line.startswith(' ') and not line.lstrip().startswith(('＋', '任务栏以外', '全部会话', '▲', '▼')):
                kinds['部门行'].append(i)
            else:
                kinds['别处'].append(i)
        kind = self.rnd.choice(sorted(kinds))
        self.done['点' + kind] += 1
        self.ui.click_line(self.rnd.choice(kinds[kind]))

    def key(self):
        k = self.rnd.choice((b'\x03', b'\x04'))
        self.done['按 Ctrl+C' if k == b'\x03' else '按 Ctrl+D'] += 1
        self.ui.key(k)

    def report(self):
        pid = self.rnd.choice([p['id'] for p in roster.load()['people']])
        posts.new_report_path(pid).write_text(self.rnd.choice(REPORTS), encoding='utf-8')

    def states(self):
        rows = [dict(self.rnd.choice(ROWS), kind=self.rnd.choice(('interactive', 'background')), sessionId=p['sid'],
                     id=p['sid'][:8], name='x') for p in roster.load()['people'] if p.get('sid') and self.rnd.random() < 0.7]
        if self.rnd.random() < 0.3:   # 花名册以外在等他的
            rows.append({'kind': 'background', 'state': 'blocked', 'sessionId': '0e0e0e0e-0000-4000-8000-00000000000%d' % self.rnd.randint(1, 9),
                         'id': '0e0e0e0e', 'name': '外面的'})
        (FAKE / 'agents.json').write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')

    OPS = (('add', 2), ('rename', 2), ('remove', 2), ('fail', 1), ('resize', 1), ('click', 4), ('key', 2), ('report', 3), ('states', 2))

    def step(self):
        name = self.rnd.choices([o for o, _ in self.OPS], [w for _, w in self.OPS])[0]
        self.done[name] += 1
        try:
            getattr(self, name)()
        except Exception as e:   # 脚本自己的一步没做成（比如正赶上那页在关）：记下来，接着跑
            self.errors.append('%s：%r' % (name, e))
        time.sleep(self.rnd.uniform(0.2, 1.2))


def setup():
    (FAKE / 'projects' / '-x').mkdir(parents=True)
    (FAKE / 'agents.json').write_text('[]', encoding='utf-8')
    now = time.time()
    (FAKE / 'usage.json').write_text(json.dumps({'rate_limits': {'five_hour': {'used_percentage': 43, 'resets_at': now + 4000},
                                                                 'seven_day': {'used_percentage': 71, 'resets_at': now + 400000}}}),
                                     encoding='utf-8')
    for p in roster.load()['people']:   # 第一次读从种子建出临时花名册；有会话 ID 的都造一份对话记录
        if p.get('sid'):
            (FAKE / 'projects' / '-x' / (p['sid'] + '.jsonl')).write_text('{}\n', encoding='utf-8')
    return Driver(SESSION, COMPANY_CLAUDE=REPO / 'tests' / 'fakes' / 'claude', FAKE_DIR=FAKE,
                  COMPANY_PROJECTS=FAKE / 'projects', COMPANY_USAGE=FAKE / 'usage.json')


def tabs_match(ui, want):
    try:
        return sorted(ui.tab_names()) == sorted(want)
    except AssertionError:
        return False


def soak(seconds, seed):
    ui, start, procs = setup(), time.time(), []
    try:
        took = ui.open()
        check('1 任务栏起来了', took is not None, '用了 %s 秒' % took)
        if took is None:
            return
        s = Soak(ui, random.Random(seed))
        t0, n0 = time.time(), agents_calls()
        while time.time() - t0 < seconds:
            s.step()
        elapsed, calls = time.time() - t0, agents_calls() - n0
        print('    做了 %d 步：%s' % (sum(v for k, v in s.done.items() if not k.startswith(('点', '按'))),
                                  '，'.join('%s %d' % kv for kv in sorted(s.done.items()))))
        print('    加过 %d 人、删过 %d 人' % (s.n_added, len(s.removed)))
        check('1 脚本自己没做成的步骤不超过 %d 个' % STEP_ERRORS_MAX, len(s.errors) <= STEP_ERRORS_MAX,
              '实际 %d 个%s' % (len(s.errors), ''.join('\n      ' + e for e in s.errors[:10])))

        # 收尾：查询恢复、窗口复原，等十几个任务栏都同步过
        (FAKE / 'agents_rc').unlink(missing_ok=True)
        ui.resize(150, 46)
        want = [p['id'] for p in roster.load()['people']] + ['_outside']
        poll(lambda: tabs_match(ui, want), 15, 0.5)
        names = ui.tab_names()
        check('2 花名册上每个人都有且只有一页，被删的人那页不在了', sorted(names) == sorted(want),
              '多出 %s，缺 %s，重复 %s；删过的 %s' % (sorted(set(names) - set(want)), sorted(set(want) - set(names)),
                                             sorted({x for x in names if names.count(x) > 1}), s.removed))
        panes = ui.panes()
        bad = [(t, x) for t in want for x in [sorted(p['title'] for p in panes if p['tab_name'] == t)] if x != ['', '任务栏']]
        dead = [(p['tab_name'], p['title']) for p in panes if p['exited']]
        check('3 每页左右两个窗格都在，进程都活着（没有退出的窗格）', not bad and not dead, '窗格不对的页 %s，退出的窗格 %s' % (bad, dead))
        dumps = {(p['tab_name'], p['title']): ui.act('dump-screen', '--pane-id', 'terminal_%d' % p['id'], '--full') for p in panes}
        tb = [k for k, v in dumps.items() if 'Traceback' in v] + (['模拟终端收到的全部输出'] if 'Traceback' in ui.term.text() else [])
        check('4 画面上没有 Python 的报错（Traceback）', not tb, '出现在 %s' % tb)
        limit = 1.5 * elapsed / 4
        check('5 claude agents 被调了 %d 次（%.0f 秒，上限每 4 秒一次的 1.5 倍 = %.1f）' % (calls, elapsed, limit), calls <= limit)
        # 任务栏没卡死：改一个名字，每一页的任务栏都在 8 秒内画出来
        roster.update(lambda d: roster.by_id(d, 'app-ios').update(name='收尾改名'))
        stuck = lambda: [t for t in want if '收尾改名' not in ui.act('dump-screen', '--pane-id', 'terminal_%d' % ui.pane(t, '任务栏')['id'])]
        poll(lambda: not stuck(), 8, 0.5)
        check('6 收尾改一个名字，每一页的任务栏都画出来了（都还在刷新）', not stuck(), '没画出来的页 %s' % stuck())

        procs = mine()
        total_cpu, rss = sum(cpu_seconds(p[3]) for p in procs), sum(int(p[2]) for p in procs)
        print('== 7. 结束时这一组进程（%d 个）的资源占用 ==' % len(procs))
        for p in procs:
            print('    pid %s  CPU %s%%  内存 %.1f MB  累计 CPU %s  %s' % (p[0], p[1], int(p[2]) / 1024, p[3], p[4][-60:]))
        print('    合计：内存 %.1f MB；累计 CPU %.1f 秒，平均占一个核的 %.1f%%（按任务栏起来到现在 %.0f 秒算）'
              % (rss / 1024, total_cpu, 100 * total_cpu / (time.time() - start), time.time() - start))
    finally:
        ui.close()
        gone = poll(lambda: not mine(), 8, 0.5)
        # 找得到这次的进程才算数：ps 看不到环境变量时 mine() 一直是空的，「退干净了」就成了空检查
        check('8 关掉测试会话之后，这次起的任务栏、对话位进程都退干净了（关之前找到过 %d 个）' % len(procs), procs and gone,
              '' if gone else '还剩 %s' % mine())


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 180
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 11
    print('== 持续运行 %.0f 秒，随机种子 %d，zellij 会话 %s，临时目录 %s ==' % (seconds, seed, SESSION, TMP), flush=True)
    try:
        soak(seconds, seed)
    except BaseException:
        traceback.print_exc()
        c.results.append(False)
    finally:
        shutil.rmtree(str(TMP), ignore_errors=True)
        c.leftovers_check('9')
    return summary('== 完 ==')


if __name__ == '__main__':
    sys.exit(main())
