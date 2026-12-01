"""测试公共基类：每个用例一个临时目录，环境变量全指向它，结束后原样恢复。"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='company-test-'))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        env = {
            'COMPANY_DATA': self.tmp / 'data',
            'COMPANY_CLAUDE': REPO / 'tests' / 'fakes' / 'claude',
            'COMPANY_ZELLIJ': REPO / 'tests' / 'fakes' / 'zellij',
            'COMPANY_PS': REPO / 'tests' / 'fakes' / 'ps',          # 不看这台机器上真的进程
            'COMPANY_PROJECTS': self.tmp / 'projects',
            'COMPANY_USAGE': self.tmp / 'usage.json',
            'COMPANY_CLAUDE_CONFIG': self.tmp / 'claude.json',   # 不存在的文件：测试不读老板真实的组织登录状态
            'COMPANY_KIMI_USAGE': self.tmp / 'kimi-usage.json',   # 不存在的文件：测试不读老板真实的 Kimi 缓存
            'COMPANY_KIMI': REPO / 'tests' / 'fakes' / 'kimi',   # 任何测试都起不了真的 kimi
            'COMPANY_DSH': REPO / 'tests' / 'fakes' / 'dsh',   # 也起不了真的 DeepSeek 框架
            'COMPANY_DSH_HOME': self.tmp / 'dsh-home',
            'COMPANY_KIMI_REFRESH': '/usr/bin/python3 %s' % (REPO / 'tests' / 'fakes' / 'kimi_refresh'),
            'COMPANY_GROK_REFRESH': '/usr/bin/true',   # 不开真的 Grok 界面抄额度
            'COMPANY_CLAUDE_SETTINGS': self.tmp / 'settings.json',   # 装好开工卡钩子：默认自检全过
            'COMPANY_SELFCHECK': REPO / 'tests' / 'fakes' / 'selfcheck',
            'COMPANY_RESUME': '/usr/bin/true',
            'COMPANY_PAIBAN_KEY_FILE': self.tmp / 'paiban-key',
            'COMPANY_PAIBAN_URL': 'https://paiban.test',
            'COMPANY_SESSION': 'test-session',
            'FAKE_DIR': self.tmp,
        }
        (self.tmp / 'settings.json').write_text(json.dumps({'hooks': {'SessionStart': [{'hooks': [
            {'type': 'command', 'command': '/usr/bin/python3 /x/bin/superclaude card 2>/dev/null || true'}]}]}}), encoding='utf-8')
        old = {k: os.environ.get(k) for k in env}
        self.addCleanup(self._restore, old)
        os.environ.update({k: str(v) for k, v in env.items()})

    @staticmethod
    def _restore(old):
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    @property
    def fakedir(self):
        return Path(os.environ['FAKE_DIR'])

    def fake(self, name, text):
        (self.fakedir / name).write_text(text, encoding='utf-8')

    def unfake(self, name):
        (self.fakedir / name).unlink()

    def _claude_rows(self):
        p = self.fakedir / 'calls.jsonl'
        return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def calls(self):
        return [r['argv'] for r in self._claude_rows()]

    def call_cwds(self):
        return [r['cwd'] for r in self._claude_rows()]

    def calls_after(self, fn):
        """执行 fn，返回执行期间新增的假 claude 调用。"""
        n = len(self.calls())
        fn()
        return self.calls()[n:]
