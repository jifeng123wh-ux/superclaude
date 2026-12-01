"""后台会话额度恢复后自动续接：认出卡在额度上的会话、判断额度是否恢复。"""
import errno
import fcntl
import json
import os
import re
import shlex
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from . import call, decide, ext, org, paths, render, roster, status

FIVE_HOURS = 5 * 3600
INTERVAL = 60
HOT = 95   # 百分比到这个数就算满着
STOP_WAIT = 60
PID_WAIT = 30
SETTLE = 2
POLL = 0.5
CONTINUE_TEXT = ('Your claude.ai usage limit has reset. Continue the task you were working on when the limit was reached; '
                 'do not repeat work that is already complete.\n\n'
                 '（superclaude 自动续接：额度已经恢复，之前「额度用完」的提示不再适用。接着干额度用完前手上那件事，已经做完的别重做。'
                 '之前在后台跑的命令可能还在跑，也可能已经跑完，先看它们的输出文件再决定。干完照原来的规矩汇报。'
                 '这条是系统在额度恢复后自动发的，不是老板的新指示。）')


def _ts(s) -> float:
    return datetime.fromisoformat(s.replace('Z', '+00:00')).astimezone(timezone.utc).timestamp()


def _blocks(rec):
    c = (rec.get('message') or {}).get('content')
    return c if isinstance(c, list) else []


def _human(rec) -> bool:
    if rec.get('isMeta') or rec.get('isCompactSummary') or rec.get('toolUseResult'):
        return False
    c = (rec.get('message') or {}).get('content')
    if isinstance(c, str):
        return bool(c)
    kinds = [b.get('type') for b in _blocks(rec) if isinstance(b, dict)]
    return 'text' in kinds and 'tool_result' not in kinds


def _kind(rec) -> Optional[str]:
    """limit 事件的种类；release 返回 'release'；人说话返回 'human'；其余 None。"""
    if rec.get('type') == 'user':
        note = rec.get('usageLimitNote')
        if rec.get('isMeta') and note == 'wrap_up':
            return 'wrap_up'
        if note == 'release':
            return 'release'
        return 'human' if _human(rec) else None
    if rec.get('type') == 'assistant' and rec.get('isApiErrorMessage') and rec.get('error') == 'rate_limit':
        if _first_text(rec).startswith("You've hit your"):
            return 'hard'
    return None


def _first_text(rec) -> str:
    first = next((b for b in _blocks(rec) if isinstance(b, dict) and b.get('type') == 'text'), {})
    return str(first.get('text', ''))


_RESET = re.compile(r'resets (\d{1,2})(?::(\d{2}))?\s*(am|pm) \(([^)]+)\)')


def _reset_ts(text, event_ts) -> Optional[float]:
    """硬到限报错里写的恢复时刻（「resets 12:20am (Asia/Shanghai)」）：取到限之后最近的那一个；读不出、或在 5 小时开外，返回 None。
    # ponytail: 这里只认「时刻 + 时区」（5 小时额度）；带日期的周额度由 _dated_reset_ts 在 _due 里单独认。"""
    m = _RESET.search(text)
    if not m:
        return None
    try:
        at = datetime.fromtimestamp(event_ts, ZoneInfo(m.group(4)))
        clock = at.replace(hour=int(m.group(1)) % 12 + (12 if m.group(3) == 'pm' else 0), minute=int(m.group(2) or 0),
                           second=0, microsecond=0)
    except (ValueError, KeyError, OSError):   # 时区名不认识、时刻不像话
        return None
    if clock <= at:
        clock += timedelta(days=1)
    return clock.timestamp() if clock.timestamp() - event_ts <= FIVE_HOURS else None


_DATED_RESET = re.compile(
    r'\bresets\s+([A-Za-z]{3})\s+(\d{1,2})\s+at\s+'
    r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s+\(([^)]+)\)', re.IGNORECASE)
_MONTHS = {name: i for i, name in enumerate(
    ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'), 1)}
_SHANGHAI = timezone(timedelta(hours=8))


def _dated_reset_ts(text, event_ts) -> Optional[float]:
    m = _DATED_RESET.search(text or '')
    if not m or m.group(6) != 'Asia/Shanghai':
        return None
    try:
        month = _MONTHS[m.group(1).lower()]
        hour = int(m.group(3))
        if not 1 <= hour <= 12:
            return None
        at = datetime.fromtimestamp(event_ts, _SHANGHAI)
        values = {'month': month, 'day': int(m.group(2)),
                  'hour': hour % 12 + (12 if m.group(5).lower() == 'pm' else 0),
                  'minute': int(m.group(4) or 0), 'second': 0, 'microsecond': 0}
        clock = at.replace(**values)
        if clock < at:
            clock = clock.replace(year=clock.year + 1)
        stamp = clock.timestamp()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    return stamp if stamp - event_ts <= 8 * 86400 else None


def limit_event(sid) -> Optional[dict]:
    """从对话记录末尾往前，第一个「到限 / 恢复 / 人说话」决定结果。卡着返回 {uuid, ts, kind}，否则 None。
    # ponytail: 只认 Claude Code 2.1.330 的两种到限写法，claude 改了写法就认不出，自检查不出来；真遇到再在自检里加样本校验。"""
    path = status._transcript(sid)
    if not path:
        return None
    ran = False   # 往前扫时见过真模型的回话
    for line in status.reverse_lines(path):
        if b'"type"' not in line:
            continue
        try:
            rec = json.loads(line)
            kind = _kind(rec)
            if kind == 'hard' and ran:
                return None   # 硬到限之后模型又真回过话（定时任务、跨会话消息触发的那几轮）：已经恢复，别再叫
            if kind in ('wrap_up', 'hard'):   # wrap_up 之后的回话就是收尾本身，不算恢复
                ts = _ts(rec['timestamp'])
                text = _first_text(rec) if kind == 'hard' else ''
                event = {'uuid': rec['uuid'], 'ts': ts, 'kind': kind,
                         'reset': _reset_ts(text, ts) if kind == 'hard' else None}
                if kind == 'hard':
                    event['text'] = text
                return event
            ran = ran or _real_reply(rec)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue   # 半截的或别种记录
        if kind:       # release / human：已经恢复
            return None
    return None


def _real_reply(rec) -> bool:
    """真模型回的话：到限的报错和 Claude Code 自己垫的那种（model 是 <synthetic>）都不算。"""
    model = (rec.get('message') or {}).get('model')
    return rec.get('type') == 'assistant' and not rec.get('isApiErrorMessage') and bool(model) and model != '<synthetic>'


def quota_ready(event_ts, limits, now) -> bool:
    if limits.get('age') is None or (limits['five'][0] is None and limits['week'][0] is None):                       # 没有额度数据：按 5 小时窗口估
        return now >= event_ts + FIVE_HOURS
    for pct, reset in (limits['five'], limits['week']):
        if pct is not None and pct >= HOT and not (reset and now >= reset):
            return False                                # 有一档满着、还没到重置时刻
    if now - limits['age'] > event_ts:                  # 文件在到限之后更新过，又没有满的档：已经恢复
        return True
    reset = limits['five'][1]                           # 数据早于到限：等到限时所在那个 5 小时窗口翻篇
    return bool(reset and reset > event_ts and now >= reset) or now >= event_ts + FIVE_HOURS


def _state_file():
    return paths.cache_dir() / 'resume.json'


def save_state(state) -> None:
    p = _state_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_text(json.dumps(state), encoding='utf-8')
    os.replace(str(tmp), str(p))


def load_state(now) -> dict:
    try:
        s = json.loads(_state_file().read_text(encoding='utf-8'))
        f = s.get('failed')
        done = s.setdefault('done', {})   # 老文件没有 done：补上，不重置 since
        if (type(s.get('since')) in (int, float) and isinstance(f, dict) and all(type(v) is str for v in f.values())
                and isinstance(done, dict) and all(type(v) is str for v in done.values())):
            return s
    except (OSError, ValueError, AttributeError):
        pass
    s = {'since': now, 'failed': {}, 'done': {}}
    save_state(s)
    return s


def pending(doc, state, retry_failed) -> list:
    out = []
    for p in roster.people(doc):
        sid = p.get('sid')
        if not sid or p.get('archived'):
            continue
        e = limit_event(sid)
        if not e or e['ts'] <= state['since']:
            continue
        if not retry_failed and e['uuid'] in (state['failed'].get(sid), state['done'].get(sid)):
            continue   # 同一次到限自动只处理一次（叫过、没叫成都算）；手动续接可以再叫
        out.append((p, e))
    return out


def _agent(rows, sid, job=None):
    matches = [r for r in rows if isinstance(r, dict) and r.get('sessionId') == sid
               and (job is None or r.get('id') == job)]
    return next((r for r in matches if r.get('pid')), matches[0] if matches else None)


def _due(event, limits) -> Optional[float]:
    """接着窗口的会话，什么时候才敢先停后叫（他那一页会断开）：只认说得出时刻的。硬到限用报错里写的恢复时刻，读不出就是 None（不动它）；
    软到限没写时刻，用额度文件里它那个 5 小时窗口的重置时刻；文件里已是之后才开始的新窗口，就用新窗口的开始时刻；再不然（旧的数）按到限后满 5 小时算。
    # ponytail: 带日期的周额度只在这里解析，别放进 _reset_ts（那会写进 event['reset']，拦住换组织后的自动续接）。"""
    if event['kind'] == 'hard':
        return event.get('reset') or _dated_reset_ts(event.get('text', ''), event['ts'])
    five = limits['five'][1]
    if five and event['ts'] < five <= event['ts'] + FIVE_HOURS:
        return five
    if five and five - FIVE_HOURS > event['ts']:
        return five - FIVE_HOURS   # 文件里已是到限之后才开始的新窗口：到限那个窗口最晚在新窗口开始时翻篇（满没满由 quota_ready 管）
    return event['ts'] + FIVE_HOURS


def wake_one(person: dict, even_attached=False, switched_at=None) -> tuple:
    """even_attached：有人接着这个会话（他打开过的 leader 页一直接着窗口）也先停后叫，那一页会回到说明屏、按回车接回去。
    # ponytail: 不看他是不是正在那页打字；卡在额度上时他多半不在，碰上了丢的是没发出去的那句话。要防就看那个终端最近的输入时间。"""
    try:
        lock = call._take_lock(person.get('dept') or '', person['name'])
    except call._CallError as e:
        return 'skip', str(e)
    try:
        # 拿到锁之后现查：等锁之前别人可能刚换过班、收工、派过活（同 handoff.run）
        try:
            cur = roster.by_id(roster.load(), person['id'])
        except roster.LOAD_ERRORS:
            return 'skip', '花名册读不了'
        sid = person.get('sid')
        if not cur or cur.get('archived') or cur.get('sid') != sid or not sid:
            return 'skip', '花名册已经改了'
        person = cur
        event = limit_event(sid)
        if event is None:
            return 'skip', '已经有人接着了'
        if (cur.get('expect_at') or 0) > event['ts']:
            return 'skip', '到限之后派过活'
        try:
            rows = ext.agents()
        except ext.ExtError:
            return 'skip', '查不到会话状态'
        agent = _agent(rows, sid) or {}
        if agent.get('status') == 'busy':
            return 'skip', '会话正在忙'
        if agent.get('status') == 'waiting':   # state=blocked 只是一轮停在等人上（限额收尾就这样），照叫
            return 'skip', '会话在等批准'
        pid = agent.get('pid')
        if pid and agent.get('kind') != 'background':
            return 'skip', '在跑的不是后台会话'
        job = agent.get('id') or sid[:8]
        name = agent.get('name') or person.get('session') or person['name']
        attached = ext.attached(job, name, sid)
        if attached is None:
            return 'skip', '查不到有没有人接着'
        if attached and switched_at is not None and time.time() - switched_at < 120:
            return 'skip', '刚切组织，给接着窗口的人留两分钟'
        if attached and not even_attached:
            return 'skip', '有人接着'
        if pid:
            if not agent.get('id'):
                return 'fail', '在跑的会话没有后台编号，不能安全停止'
            ext.stop(job)
            deadline = time.monotonic() + STOP_WAIT
            while True:
                try:
                    current = _agent(ext.agents(), sid, job)
                except ext.ExtError:
                    current = {'pid': pid}   # 偶发查不到：接着等到截止时间
                if not current or not current.get('pid'):
                    break
                if time.monotonic() >= deadline:
                    return 'fail', 'stop 后会话的 pid 一直没清掉'
                time.sleep(POLL)
            deadline = time.monotonic() + PID_WAIT
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                except PermissionError:
                    pass   # 还在（别的用户的进程）：接着等
                if time.monotonic() >= deadline:
                    return 'fail', '原进程 %s 一直没退出' % pid
                time.sleep(POLL)
            time.sleep(SETTLE)
        ext.bg_wake(sid, CONTINUE_TEXT)
    except ext.CopyStarted as e:
        new_sid = call._find_sid(e.job)
        try:   # 同 call：没查到新会话 ID 也要把旧的挪进 old_sids，免得 --list 还列它、被再叫一次
            roster.update(lambda d: call._repoint(d, person['id'], person.get('session'), new_sid))
        except roster.LOAD_ERRORS as update_error:
            return 'fail', '另起了一份新会话（后台编号 %s），但花名册没改上：%s' % (e.job, update_error)
        if not new_sid:
            return 'copy', '另起了一份新会话（后台编号 %s），花名册里先只记了名字，没查到新会话 ID' % e.job
        return 'copy', '另起了一份新会话（后台编号 %s），花名册已改指它' % e.job
    except ext.ExtError as e:
        return 'fail', str(e)
    finally:
        lock.close()
    return 'woke', '叫醒了，接着干'


def _write_log(person, text):
    path = paths.cache_dir() / 'resume.log'
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())
    text = ' '.join(str(text).splitlines())
    with open(str(path), 'a', encoding='utf-8') as log:
        log.write('%s 「%s」：%s\n' % (stamp, roster.title(person), text))


def run(mode: str) -> tuple:
    if mode not in ('now', 'list', 'auto'):
        raise ValueError('续接模式不认识：%s' % mode)
    path = paths.cache_dir() / 'resume.lock'
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = open(str(path), 'a')
    except OSError as e:
        return 1, ['续接锁用不了：%s' % e]
    with lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as e:
                if e.errno == errno.EINTR:
                    continue
                if e.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    return 1, ['另一个续接正在跑，这次先不做。']
                return 1, ['续接锁用不了：%s' % e]
        org_state = org.observe(time.time(), render.read_limits()) if mode == 'auto' else {}
        switched_at = org_state.get('switched_at')
        if type(switched_at) not in (int, float):
            switched_at = None
        if mode == 'auto':   # 顺这一分钟一次的节拍，把他在拍板页上的新回话送给提的人
            try:
                for person, text in decide.deliver():
                    _write_log(person, text)
            except Exception:   # 送回话出什么事都不能连累续接
                pass
        state = load_state(time.time())
        doc = roster.load()
        items = pending(doc, state, retry_failed=(mode != 'auto'))
        if mode == 'list':
            lines = []
            for person, event in items:
                line = '「%s」：到限于 %s' % (roster.title(person), time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(event['ts'])))
                tokens = call.history_tokens(person)
                if tokens is None:
                    line += '；历史长度读不出'
                elif tokens > call.WAKE_LIMIT:
                    line += '；历史很长（约 %s），切组织后第一次叫醒很贵，可以先换班' % call.wan(tokens)
                lines.append(line)
            save_state(state)
            return 0, lines or ['没有卡在额度上的会话。']
        if not items:
            save_state(state)
            return 0, [] if mode == 'auto' else ['没有卡在额度上的会话。']
        lines = []
        failed = False
        for person, event in items:
            now = time.time()   # 报错里写了恢复时刻的，到点之前不叫：额度文件会被界面重画刷新，里面的数可能还是老的
            limits = render.read_limits()
            switched = switched_at is not None and event['ts'] < switched_at
            if mode == 'auto' and not switched and ((event.get('reset') or 0) > now or not quota_ready(event['ts'], limits, now)):
                continue
            due = _due(event, limits)
            even_attached = mode == 'now' or switched or (due is not None and due <= now)
            result, detail = wake_one(person, even_attached, switched_at if switched else None)   # 手动续接是明说要叫，接着窗口的也叫
            if result == 'skip':
                if mode == 'now':
                    lines.append('「%s」：没叫——%s' % (roster.title(person), detail))
                continue
            if result == 'fail':
                state['failed'][person['sid']] = event['uuid']
                failed = True
                detail = '没叫成——' + detail
            else:
                state['done'][person['sid']] = event['uuid']
                if result == 'woke':
                    detail = '叫醒了，接着干'
            lines.append('「%s」：%s' % (roster.title(person), detail))
            _write_log(person, detail)
        save_state(state)
        return (1 if failed else 0), lines


def maybe_start(now=None) -> bool:
    """到 60 秒就在后台跑一次 `superclaude 续接 --auto`；拿不到锁、文件或命令有问题都静默跳过。"""
    now = time.time() if now is None else now
    lock = paths.cache_dir() / 'resume-start.lock'
    stamp = paths.cache_dir() / 'resume-at'
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(str(lock), 'a') as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                if now - stamp.stat().st_mtime < INTERVAL:
                    return False
            except OSError:
                pass
            command = os.environ.get('COMPANY_RESUME')
            argv = shlex.split(command) if command else [sys.executable, str(paths.repo() / 'bin' / 'superclaude'), '续接', '--auto']
            stamp.touch(exist_ok=True)
            os.utime(str(stamp), (now, now))
            return bool(argv) and ext.start_detached(argv)
    except (OSError, ValueError):
        return False
