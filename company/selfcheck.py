"""自检：外部依赖（claude、zellij、额度数据、钩子、花名册）变了，用一句话点名报出来。"""
import fcntl
import json
import os
import shlex
import sys
import time
from typing import Optional

from . import ext, paths, roster

NEEDED_FLAGS = ('--bg', '--resume', '--name', '--model', '--effort', '--remote-control', 'attach')
INTERVAL = 3600
USAGE_MAX_AGE = 12 * 3600


def run(now=None) -> list:
    now = time.time() if now is None else now
    out = []
    try:
        rc, text = ext.claude_out(['--version'])
        if rc != 0:
            raise ext.ExtError('退出码 %d' % rc)
    except ext.ExtError as e:
        out.append('claude 命令起不来：%s' % e)
    else:   # claude 都起不来，后面两项只会重复报同一件事
        try:
            helptext = ext.claude_out(['--help'])[1]
            out += ['claude --help 里找不到 %s：后台新开、叫醒、接入会话、总裁办公室连手机靠它' % f for f in NEEDED_FLAGS if f not in helptext]
        except ext.ExtError as e:
            out.append('claude --help 用不了：%s' % e)
        try:
            rows = ext.agents(True)
            for f in ('sessionId', 'kind'):
                if any(isinstance(r, dict) and f not in r for r in rows):
                    out.append('claude agents 的输出少了字段 %s：任务栏靠它认人' % f)
        except ext.ExtError as e:
            out.append('claude agents --json 用不了：%s' % e)
    try:
        v = ext.zellij_out(['--version'])[1].strip()
        if not v.startswith('zellij 0.44'):
            out.append('zellij 换了版本（现在 %s，按 0.44 测的）：先跑一遍 tests/gate 再用' % v)
    except ext.ExtError as e:
        out.append('zellij 起不来：%s' % e)
    u = paths.usage_file()
    try:
        age = now - u.stat().st_mtime
    except OSError:
        age = None
    if age is None:
        out.append('额度数据 不在（%s）：额度条可能是旧的' % u)
    elif age > USAGE_MAX_AGE:
        out.append('额度数据 %d 小时没更新（%s）：额度条可能是旧的' % (age // 3600, u))
    if not _hook_installed():
        out.append('开工卡钩子没装（%s）：会话开工不知道自己是谁' % paths.claude_settings())
    try:
        roster.load()
    except Exception as e:   # 手改写错时不一定是 RosterError
        out.append('花名册读不了：%s' % e)
    return out


def _hook_installed() -> bool:
    try:
        doc = json.loads(paths.claude_settings().read_text(encoding='utf-8'))
        return any('superclaude card' in h.get('command', '')
                   for g in doc['hooks']['SessionStart'] for h in g.get('hooks', []))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def save(problems, now=None) -> None:
    f = paths.cache_dir() / 'selfcheck.json'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({'at': time.time() if now is None else now, 'problems': list(problems)}, ensure_ascii=False),
                 encoding='utf-8')


def cached() -> Optional[dict]:
    try:
        d = json.loads((paths.cache_dir() / 'selfcheck.json').read_text(encoding='utf-8'))
        return d if isinstance(d['problems'], list) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def summary() -> str:
    d = cached()
    p = d['problems'] if d else []
    if not p:
        return ''
    return '自检没过：%s%s · 运行 superclaude check 看全部' % (p[0], '（共 %d 条）' % len(p) if len(p) > 1 else '')


def maybe_start(now=None) -> bool:
    """到 3600 秒就在后台跑一次 `superclaude check --quiet`；拿不到锁、文件或命令有问题都静默跳过。"""
    now = time.time() if now is None else now
    lock = paths.cache_dir() / 'selfcheck.lock'
    stamp = paths.cache_dir() / 'selfcheck-at'
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(str(lock), 'a') as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                if now - stamp.stat().st_mtime < INTERVAL:
                    return False
            except OSError:
                pass
            command = os.environ.get('COMPANY_SELFCHECK')
            argv = shlex.split(command) if command else [sys.executable, str(paths.repo() / 'bin' / 'superclaude'), 'check', '--quiet']
            stamp.touch(exist_ok=True)
            os.utime(str(stamp), (now, now))
            return bool(argv) and ext.start_detached(argv)
    except (OSError, ValueError):
        return False


def main(quiet=False) -> int:
    problems = run()
    save(problems)
    if not quiet:
        print('\n'.join(problems) if problems else '自检通过：claude、zellij、开工卡钩子、额度数据、花名册都正常。')
    return 1 if problems else 0
