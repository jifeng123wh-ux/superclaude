"""所有文件路径的唯一出处。每次调用都现读环境变量，测试可以随时改。"""
import hashlib
import os
from pathlib import Path


def repo() -> Path:
    # 从本文件位置推出仓库根，不依赖当前目录
    return Path(__file__).resolve().parent.parent


def data() -> Path:
    # 不能放在任何 git 仓库里：后台会话的当前目录进了仓库，就不许直接改仓库里的文件，汇报会写进 worktree 副本
    return Path(os.environ.get('COMPANY_DATA') or Path.home() / 'agent-company-data')


def roster_file() -> Path:
    return data() / 'roster.json'


def post_file(pid: str) -> Path:
    return data() / 'posts' / (pid + '.md')


def reports_dir(pid: str) -> Path:
    return data() / 'reports' / pid


def decisions_dir() -> Path:
    return data() / 'decisions'


def paiban_key_file() -> Path:
    return Path(os.environ.get('COMPANY_PAIBAN_KEY_FILE') or Path.home() / '.superclaude_paiban_key')


def paiban_url() -> str:
    return (os.environ.get('COMPANY_PAIBAN_URL') or 'https://paiban.example.com').rstrip('/')


def cache_dir() -> Path:
    return data() / 'cache'


def helper_rules_dir() -> Path:
    return data() / 'helper-rules'


def assist_dir() -> Path:
    return cache_dir() / 'assist'


def assist_log() -> Path:
    return data() / 'assist-log.jsonl'


def usage_file() -> Path:
    return Path(os.environ.get('COMPANY_USAGE') or Path.home() / '.claude' / 'statusline-last.json')


def claude_config() -> Path:
    return Path(os.environ.get('COMPANY_CLAUDE_CONFIG') or Path.home() / '.claude.json')


def org_state_file() -> Path:
    return cache_dir() / 'claude-orgs.json'


def kimi_usage_file() -> Path:
    # 老板自己的 Kimi 状态栏脚本写的额度缓存；任务栏只读它
    return Path(os.environ.get('COMPANY_KIMI_USAGE') or Path.home() / '.kimi-code' / 'statusline' / 'usage-cache.json')


def grok_usage_file() -> Path:
    # Grok 的额度缓存：company/grokusage.py 从 Grok 界面里抄出来写的，格式同 Kimi 的
    return cache_dir() / 'grok-usage.json'


def projects_dir() -> Path:
    return Path(os.environ.get('COMPANY_PROJECTS') or Path.home() / '.claude' / 'projects')


def starting_file(session_name: str) -> Path:
    # 开工标记：新会话还没有会话 ID 时，靠会话名认出它是谁
    return cache_dir() / 'starting' / (hashlib.sha256(session_name.encode('utf-8')).hexdigest() + '.json')


def claude_settings() -> Path:
    return Path(os.environ.get('COMPANY_CLAUDE_SETTINGS') or Path.home() / '.claude' / 'settings.json')
