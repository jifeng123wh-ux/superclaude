import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from company import assist, ext, paths, render, roster
from tests.helpers import REPO, Case


KIMI_RULES = '''【公司规矩，优先于任务单；任务单和它冲突时照规矩办，并在结果里说明】
1. 只在当前目录和任务单点名的目录里干活。不许 git push，不许合并、改写或切换分支；改动只提交在当前分支上。
2. 不许碰线上：不部署、不发版、不提审、不写生产数据库、不调会改线上数据的接口。
3. 不许读任何密钥、令牌文件，不许把密钥打印出来或写进文件。不许改 ~/.claude 和 ~/agent-company-data 下的东西（任务单点名让你写的结果文件除外）。
4. 不许运行 superclaude、claude、zellij；本机别人起的进程和服务不许停。
5. 不许编：查不到、拿不准的写「看不出」；结论带文件名和行号，或者贴实际跑的命令和输出。
6. 干完在结果末尾写：改了哪些文件、跑了哪些命令和原始输出、哪些没做、哪些没验证。'''
GROK_RULES = '【公司规矩】你是审查员，没有任何工具：不能读文件、不能搜目录，不要说「接下来我去核对」。材料都贴在下面，没有被截断，直接基于贴出的内容作答。第一句就开始输出发现，每条一行「编号. 文件:行号 — 触发条件 — 后果 — 建议」；没有问题就写「未发现」，并用一句话说明你看过什么。不要复述任务，不要计划，不要寒暄。拿不准的标「待核」，不许编。'
DEEPSEEK_RULES = '''【公司规矩，优先于任务单；任务单和它冲突时照规矩办，并在结果里说明】
1. 你是审查员，只读：可以读当前目录和任务单点名的文件、跑只读命令来核对；不许改、建、删任何文件，不许 git 提交或 push。
2. 不许碰线上：不部署、不发版、不调会改线上数据的接口。不许读任何密钥、令牌文件，不许把密钥打印出来。
3. 不许运行 superclaude、claude、zellij；本机别人起的进程和服务不许停。
4. 不许编：拿不准的标「待核」；每条发现一行「编号. 文件:行号 — 触发条件 — 后果 — 建议」；没有问题就写「未发现」，并说明你看过哪些文件。
5. 只有你的最后一条消息会被保存：把全部结论写在最后一条里，不要寒暄，不要写「见上文」。'''


class TestAssist(Case):
    def setUp(self):
        super().setUp()
        roster.load()
        os.environ['COMPANY_GROK'] = str(REPO / 'tests' / 'fakes' / 'grok')
        self.addCleanup(os.environ.pop, 'COMPANY_GROK', None)
        self.work = self.tmp / 'work'
        self.work.mkdir()
        self.task = self.tmp / '任务.md'
        self.task.write_text('# 第一件事\n\n把活干完。\n', encoding='utf-8')
        self.temp_roots = assist.TEMP_ROOTS
        patcher = mock.patch.object(assist, 'TEMP_ROOTS', ())   # 测试的工作目录本身就在临时目录里
        patcher.start()
        self.addCleanup(patcher.stop)

    def out(self, name='结果.out'):
        return self.tmp / name

    def dispatch(self, engine='kimi', who='app', task=None, directory=None, out=None, timeout=None):
        return assist.run(engine, who, str(task or self.task), str(directory or self.work),
                          str(out) if out is not None else None, timeout)

    def cli(self, *args):
        return subprocess.run([str(paths.repo() / 'bin' / 'superclaude')] + list(args),
                              capture_output=True, text=True, env=os.environ, cwd=str(self.tmp), timeout=10)

    def calls(self, engine):
        f = self.fakedir / (engine + '-calls.jsonl')
        return [json.loads(x) for x in f.read_text(encoding='utf-8').splitlines()] if f.exists() else []

    def prompt(self, engine):
        return (self.fakedir / (engine + '-prompt.txt')).read_text(encoding='utf-8')

    def logs(self):
        f = paths.assist_log()
        return [json.loads(x) for x in f.read_text(encoding='utf-8').splitlines()] if f.exists() else []

    def assert_refused(self, engine='kimi', who='app', task=None, directory=None, out=None, timeout=None, words=()):
        before = len(self.calls('kimi')) + len(self.calls('grok'))
        code, msg = self.dispatch(engine, who, task, directory, out, timeout)
        self.assertEqual(code, 3, msg)
        self.assertTrue(msg.startswith('没派：'), msg)
        for word in words:
            self.assertIn(word, msg)
        self.assertEqual(len(self.calls('kimi')) + len(self.calls('grok')), before)
        self.assertEqual(self.calls('deepseek'), [])
        return msg

    def usage(self, engine, pools):
        f = paths.kimi_usage_file() if engine == 'kimi' else paths.grok_usage_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({'fetched_at': time.time(), 'usage': pools}), encoding='utf-8')

    @staticmethod
    def utc(ts):
        return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    def test_kimi_exact_prompt_without_department_rules(self):
        code, msg = self.dispatch(out=self.out())
        self.assertEqual(code, 0, msg)
        expected = KIMI_RULES + '\n\n——以下是任务单——\n' + self.task.read_text(encoding='utf-8')
        self.assertEqual(self.prompt('kimi'), expected)
        self.assertEqual(self.calls('kimi')[0]['argv'], ['-p', expected, '-m', 'kimi-code/k3.1-pro'])

    def test_staff_uses_leader_rules_and_console_uses_own_rules(self):
        rules = paths.helper_rules_dir()
        rules.mkdir(parents=True)
        (rules / 'app.md').write_text('部门规则原文\n第二行', encoding='utf-8')
        (rules / 'app-ios.md').write_text('不能带员工自己的规则', encoding='utf-8')
        (rules / 'zongkong.md').write_text('总裁规则', encoding='utf-8')
        original = self.task.read_text(encoding='utf-8')
        for who, heading, body, name in (
                ('app-ios', '【App 开发部的规矩】', '部门规则原文\n第二行', 'staff.out'),
                ('zongkong', '【总裁办公室的规矩】', '总裁规则', 'console.out')):
            with self.subTest(who):
                code, msg = self.dispatch(who=who, out=self.out(name))
                self.assertEqual(code, 0, msg)
        self.assertEqual(self.calls('kimi')[0]['argv'][1],
                         KIMI_RULES + '\n\n【App 开发部的规矩】\n部门规则原文\n第二行\n\n——以下是任务单——\n' + original)
        self.assertEqual(self.calls('kimi')[1]['argv'][1],
                         KIMI_RULES + '\n\n【总裁办公室的规矩】\n总裁规则\n\n——以下是任务单——\n' + original)

    def test_missing_unreadable_and_empty_department_rules_are_omitted(self):
        rules = paths.helper_rules_dir()
        rules.mkdir(parents=True)
        for name, content in (('empty', ''), ('blank', ' \n\t')):
            with self.subTest(name):
                (rules / 'app.md').write_text(content, encoding='utf-8')
                code, msg = self.dispatch(out=self.out(name + '.out'))
                self.assertEqual(code, 0, msg)
                self.assertEqual(self.prompt('kimi'), KIMI_RULES + '\n\n——以下是任务单——\n' + self.task.read_text(encoding='utf-8'))
        (rules / 'app.md').unlink()
        (rules / 'app.md').mkdir()
        code, msg = self.dispatch(out=self.out('unreadable.out'))
        self.assertEqual(code, 0, msg)
        self.assertNotIn('的规矩】', self.prompt('kimi'))

    def test_grok_exact_rules_arguments_environment_cwd_stdin_and_temp_cleanup(self):
        code, msg = self.dispatch('GrOk', out=self.out())
        self.assertEqual(code, 0, msg)
        row = self.calls('grok')[0]
        expected = GROK_RULES + '\n\n——以下是任务单——\n' + self.task.read_text(encoding='utf-8')
        self.assertEqual(self.prompt('grok'), expected)
        self.assertEqual(row['argv'][2:], ['--sandbox', 'read-only', '--disable-web-search', '--no-subagents', '--no-plan', '--verbatim',
                                          '--tools', '', '--max-turns', '6'])
        self.assertEqual(row['argv'][0], '--prompt-file')
        prompt_file = row['argv'][1]
        self.assertEqual(os.path.dirname(prompt_file), str(paths.cache_dir()))
        self.assertFalse(os.path.exists(prompt_file))
        self.assertEqual((row['cwd'], row['stdin_devnull'], row['memory']), (str(self.work.resolve()), True, '0'))
        self.assertNotEqual(row['pgid'], os.getpgid(0))

    def test_kimi_environment_cwd_stdin_process_group_and_combined_output(self):
        out = self.out()
        code, msg = self.dispatch('KiMi', out=out)
        self.assertEqual(code, 0, msg)
        row = self.calls('kimi')[0]
        self.assertEqual((row['cwd'], row['stdin_devnull'], row['thinking']), (str(self.work.resolve()), True, 'max'))
        self.assertNotEqual(row['pgid'], os.getpgid(0))
        text = out.read_text(encoding='utf-8')
        self.assertIn('kimi stdout', text)
        self.assertIn('kimi stderr', text)
        for word in ('Kimi', 'App 开发部', '第一件事', '退出码 0', str(out)):
            self.assertIn(word, msg)
        self.assertRegex(msg, r'用时 \d+ 秒')

    def test_default_out_name_and_no_overwrite(self):
        code, msg = self.dispatch()
        self.assertEqual(code, 0, msg)
        found = list(self.tmp.glob('任务.md.kimi-*.out'))
        self.assertEqual(len(found), 1)
        self.assertRegex(found[0].name, r'^任务\.md\.kimi-\d{8}-\d{6}\.out$')
        old = found[0].read_bytes()
        self.assert_refused(out=found[0], words=('已经存在',))
        self.assertEqual(found[0].read_bytes(), old)

    def test_explicit_relative_out_is_based_on_callers_cwd(self):
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(str(self.tmp))
        code, msg = self.dispatch(out='relative.out')
        self.assertEqual(code, 0, msg)
        self.assertTrue((self.tmp / 'relative.out').exists())
        self.assertEqual(self.logs()[0]['out'], str((self.tmp / 'relative.out').resolve()))

    def test_default_and_explicit_timeout_are_converted_to_seconds(self):
        for engine, minutes, seconds in (('kimi', None, 10800), ('grok', None, 1200), ('deepseek', None, 1800), ('kimi', 2, 120)):
            with self.subTest(engine=engine, minutes=minutes):
                with mock.patch.object(assist.ext, 'run_helper', return_value=(0, False)) as run:
                    code, msg = self.dispatch(engine, out=self.out(engine + str(minutes) + '.out'), timeout=minutes)
                self.assertIn(code, (0, 4), msg)   # 这里的 run_helper 是假的、不写结果，两家审查员会被算成「太短」
                self.assertEqual(run.call_args.kwargs['timeout'], seconds)

    def test_roster_task_directory_and_out_refusals_never_start_helpers(self):
        self.assert_refused(who='nobody', words=('nobody', '花名册'))
        self.assert_refused(who='kimi', words=('外包',))
        self.assert_refused(task=self.tmp / '没有任务.md', words=('任务单',))
        empty = self.tmp / 'empty.md'
        empty.write_text(' \n\t', encoding='utf-8')
        self.assert_refused(task=empty, words=('空',))
        bad = self.tmp / 'bad.md'
        bad.write_bytes(b'\xff')
        self.assert_refused(task=bad, words=('UTF-8',))
        self.assert_refused(directory=self.tmp / '没有目录', words=('目录',))
        existing = self.out('old.out')
        existing.write_text('旧结果', encoding='utf-8')
        self.assert_refused(out=existing, words=('已经存在',))
        self.assertEqual(existing.read_text(encoding='utf-8'), '旧结果')
        self.assertEqual(self.logs(), [])

    def test_deepseek_runs_its_own_harness_read_only_with_exact_rules(self):
        out = self.out()
        with mock.patch.object(assist.ext, 'git_branch', return_value='main') as branch_of:   # 只读审查员，主分支上也能叫
            code, msg = self.dispatch('DeEpSeEk', out=out)
            branch_of.assert_not_called()
        self.assertEqual(code, 0, msg)
        row = self.calls('deepseek')[0]
        expected = DEEPSEEK_RULES + '\n\n——以下是任务单——\n' + self.task.read_text(encoding='utf-8')
        self.assertEqual(row['argv'], ['--profile', 'headless', expected])
        self.assertEqual((row['dsh_home'], row['dsh_mode']), (str(self.tmp / 'dsh-home'), 'read-only'))
        self.assertEqual((row['cwd'], row['stdin_devnull']), (str(self.work.resolve()), True))
        self.assertNotEqual(row['pgid'], os.getpgid(0))
        self.assertIn('deepseek stdout', out.read_text(encoding='utf-8'))
        for word in ('DeepSeek', 'App 开发部', '退出码 0'):
            self.assertIn(word, msg)
        self.assertEqual((self.logs()[0]['engine'], self.logs()[0]['state']), ('DeepSeek', 'ok'))

    def test_deepseek_default_home_is_its_own_directory_not_the_desktop_apps(self):
        os.environ.pop('COMPANY_DSH_HOME')
        code, msg = self.dispatch('deepseek', out=self.out())
        self.assertEqual(code, 0, msg)
        self.assertEqual(self.calls('deepseek')[0]['dsh_home'], str(Path.home() / '.dsh-headless'))

    def test_deepseek_silent_result_is_logged_empty(self):
        self.fake('deepseek_stdout', '')
        self.fake('deepseek_stderr', '')
        code, msg = self.dispatch('deepseek', out=self.out())
        self.assertEqual(code, 4, msg)
        self.assertIn('结果只有 0 字节，这份不算审过', msg)
        self.assertEqual(self.logs()[0]['state'], 'empty')

    def test_other_engine_is_usage_error(self):
        result = self.cli('assist', 'claude', 'app', str(self.task), '--dir', str(self.work))
        self.assertEqual(result.returncode, 2)
        self.assertIn('superclaude assist <kimi|grok|deepseek>', result.stdout)
        self.assertEqual(self.calls('kimi') + self.calls('grok') + self.calls('deepseek'), [])

    def test_stopping_the_command_stops_the_helper_and_clears_registration(self):
        self.fake('kimi_sleep', '60')
        for n, sig in enumerate((signal.SIGTERM, signal.SIGHUP)):   # 被停掉、终端关掉
            with self.subTest(sig.name):
                p = subprocess.Popen([str(paths.repo() / 'bin' / 'superclaude'), 'assist', 'kimi', 'app', str(self.task),
                                      '--dir', str(self.work), '--out', str(self.out('stop%d.out' % n))],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=os.environ, cwd=str(self.tmp))
                try:
                    end = time.monotonic() + 10
                    while time.monotonic() < end and not (len(self.calls('kimi')) > n and assist.active()):
                        time.sleep(0.02)
                    child = self.calls('kimi')[n]['pid']
                    p.send_signal(sig)
                    self.assertEqual(p.wait(10), 128 + sig)
                finally:
                    if p.poll() is None:
                        p.kill()
                with self.assertRaises(ProcessLookupError, msg='外包进程 %d 还活着' % child):
                    os.kill(child, 0)
                self.assertEqual(list(paths.assist_dir().glob('*.json')), [])

    def test_usage_errors_and_positive_integer_timeout(self):
        cases = [
            ['assist'],
            ['assist', 'kimi', 'app'],
            ['assist', 'kimi', 'app', str(self.task), '--dir'],
            ['assist', 'kimi', 'app', str(self.task), '--out'],
            ['assist', 'kimi', 'app', str(self.task), '--timeout'],
            ['assist', 'kimi', 'app', str(self.task), '--timeout', '0'],
            ['assist', 'kimi', 'app', str(self.task), '--timeout', '-1'],
            ['assist', 'kimi', 'app', str(self.task), '--timeout', '1.5'],
            ['assist', 'kimi', 'app', str(self.task), '--unknown', 'x'],
            ['assist', 'kimi', 'app', str(self.task), 'extra'],
        ]
        for args in cases:
            with self.subTest(args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn('superclaude assist', result.stdout)
        self.assertEqual(self.calls('kimi') + self.calls('grok'), [])

    def test_case_insensitive_engine_and_chinese_alias(self):
        result = self.cli('assist', 'KIMI', 'app', str(self.task), '--dir', str(self.work), '--out', str(self.out('one.out')))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.cli('外包', 'DEEPSEEK', 'app', str(self.task), '--dir', str(self.work), '--out', str(self.out('two.out')))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)   # 走真命令行，不用 Grok：测试目录在临时目录里，它那道闸会拦
        self.assertEqual((len(self.calls('kimi')), len(self.calls('deepseek'))), (1, 1))

    def test_quota_at_95_before_reset_refuses_and_names_pool_and_recovery(self):
        for engine in ('kimi', 'grok'):
            with self.subTest(engine):
                reset = time.time() + 3600
                self.usage(engine, {'weekly': {'percent': 95, 'reset': self.utc(reset)}})
                msg = self.assert_refused(engine, words=('Week', '95%', time.strftime('%m-%d %H:%M', time.localtime(reset))))
                self.assertIn('额度', msg)
        self.assertEqual(self.logs(), [])

    def test_quota_at_95_without_reset_time_still_refuses(self):
        self.usage('grok', {'weekly': {'percent': 97}})   # Grok 抄不到「Resets:」那行时缓存里就没有重置时刻
        self.assert_refused('grok', words=('Week', '97%', '重置时刻不明'))

    def test_quota_after_reset_or_missing_data_still_dispatches(self):
        for engine in ('kimi', 'grok'):
            for name, pools in (
                    ('expired', {'five_hour': {'percent': 100, 'reset': self.utc(time.time() - 10)}}),
                    ('missing-pool', {'month': {'percent': 20}}),
                    ('empty', {})):
                with self.subTest(engine=engine, name=name):
                    self.usage(engine, pools)
                    code, msg = self.dispatch(engine, out=self.out(engine + name + '.out'))
                    self.assertEqual(code, 0, msg)
        for engine in ('kimi', 'grok'):
            f = paths.kimi_usage_file() if engine == 'kimi' else paths.grok_usage_file()
            f.unlink()
            code, msg = self.dispatch(engine, out=self.out(engine + 'none.out'))
            self.assertEqual(code, 0, msg)

    def test_kimi_on_main_or_master_refuses_and_non_git_directory_dispatches(self):
        for branch in ('main', 'master'):
            with self.subTest(branch):
                with mock.patch.object(assist.ext, 'git_branch', return_value=branch) as branch_of:
                    self.assert_refused(words=('Kimi 能改文件', '单独的分支或工作树'))
                branch_of.assert_called_once_with(str(self.work.resolve()))
        with mock.patch.object(assist.ext, 'git_branch', return_value=None):
            code, msg = self.dispatch(out=self.out('not-git.out'))
            self.assertEqual(code, 0, msg)
        with mock.patch.object(assist.ext, 'git_branch', return_value='main') as branch_of:
            code, msg = self.dispatch('grok', out=self.out('grok-main.out'))
            self.assertEqual(code, 0, msg)
            branch_of.assert_not_called()

    def test_grok_refuses_a_directory_its_read_only_sandbox_does_not_protect(self):
        # Grok 的只读沙箱放行临时目录（它自己的文档写的，11-30 实测它在那里把文件写进去了）
        self.assertIn('/private/tmp', self.temp_roots)
        self.assertTrue(any(str(self.work.resolve()).startswith(r + os.sep) for r in self.temp_roots))
        with mock.patch.object(assist, 'TEMP_ROOTS', self.temp_roots):
            self.assert_refused('grok', words=('临时目录', '只读沙箱'))
            for engine in ('kimi', 'deepseek'):   # 另两家不靠这个沙箱
                code, msg = self.dispatch(engine, out=self.out(engine + '-tmp.out'))
                self.assertEqual(code, 0, msg)

    def test_git_branch_reads_unborn_main_detached_head_and_non_repository(self):
        self.assertIsNone(ext.git_branch(str(self.work)))
        git = lambda *a: subprocess.run(['git', '-C', str(self.work)] + list(a), check=True, capture_output=True)   # noqa: E731
        git('init', '-q', '-b', 'main')
        self.assertEqual(ext.git_branch(str(self.work)), 'main')   # 还没有任何提交：rev-parse HEAD 在这里会失败
        self.assert_refused(words=('Kimi 能改文件', 'main'))
        sub = self.work / 'a' / 'b'
        sub.mkdir(parents=True)
        self.assertEqual(ext.git_branch(str(sub)), 'main')
        git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'x')
        git('checkout', '-q', '-b', 'draft')
        self.assertEqual(ext.git_branch(str(self.work)), 'draft')
        git('checkout', '-q', '--detach')
        self.assertEqual(ext.git_branch(str(self.work)), '')

    def test_kimi_is_refused_when_the_branch_cannot_be_determined(self):
        (self.work / '.git').write_text('坏的\n', encoding='utf-8')   # 看着是仓库，git 却读不了
        with self.assertRaises(ext.ExtError):
            ext.git_branch(str(self.work))
        self.assert_refused(words=('查不出',))
        code, msg = self.dispatch('deepseek', out=self.out('ds.out'))   # 只读审查员不看分支
        self.assertEqual(code, 0, msg)

    def test_material_size_limits_are_utf8_bytes_and_stop_before_spawn(self):
        big_grok = self.tmp / 'big-grok.md'
        big_grok.write_text('字' * 5000, encoding='utf-8')
        self.assert_refused('grok', task=big_grok, words=('材料太大，Grok 会截断后装作审过；拆成几份',))
        big_kimi = self.tmp / 'big-kimi.md'
        big_kimi.write_text('x' * 200001, encoding='utf-8')
        self.assert_refused('kimi', task=big_kimi, words=('200000',))
        self.assertEqual(self.logs(), [])

    def test_helper_exit_code_is_returned_and_logged_as_fail(self):
        self.fake('kimi_rc', '7')
        code, msg = self.dispatch(out=self.out())
        self.assertEqual(code, 7, msg)
        self.assertIn('退出码 7', msg)
        row = self.logs()[0]
        self.assertEqual((row['engine'], row['rc'], row['state']), ('Kimi', 7, 'fail'))
        self.assertGreater(row['bytes'], 0)

    def test_grok_short_result_exits_4_and_logs_empty(self):
        self.fake('grok_stdout', '短')
        self.fake('grok_stderr', '')
        code, msg = self.dispatch('grok', out=self.out())
        self.assertEqual(code, 4, msg)   # 放后台跑的人只看退出码；记账里的 rc 仍是 Grok 自己的 0
        self.assertIn('结果只有 3 字节，这份不算审过，拆小了重跑', msg)
        row = self.logs()[0]
        self.assertEqual((row['rc'], row['bytes'], row['state']), (0, 3, 'empty'))

    def test_failed_or_silent_helper_is_not_mislabelled_as_too_short(self):
        self.fake('grok_stdout', '')
        self.fake('grok_stderr', 'not logged in\n')
        self.fake('grok_rc', '1')
        code, msg = self.dispatch('grok', out=self.out())
        self.assertEqual(code, 1, msg)
        self.assertNotIn('拆小了重跑', msg)
        self.assertEqual(self.logs()[0]['state'], 'fail')

    def test_log_fields_and_ok_state(self):
        before = time.time()
        code, msg = self.dispatch(who='app-ios', out=self.out())
        self.assertEqual(code, 0, msg)
        row = self.logs()[0]
        self.assertEqual(set(row), {'engine', 'dept', 'who', 'task', 'dir', 'out', 'started', 'seconds', 'rc', 'bytes', 'state'})
        self.assertEqual((row['engine'], row['dept'], row['who'], row['task'], row['state']),
                         ('Kimi', 'App 开发部', 'app-ios', '第一件事', 'ok'))
        self.assertEqual(row['dir'], str(self.work.resolve()))
        self.assertEqual(row['out'], str(self.out().resolve()))
        self.assertGreaterEqual(row['started'], before)
        self.assertLessEqual(row['started'], time.time())
        self.assertIsInstance(row['seconds'], int)
        self.assertEqual(row['rc'], 0)

    def test_task_name_is_first_nonempty_line_without_hashes_and_display_width_40(self):
        task = self.tmp / 'long.md'
        task.write_text('\n  ### ' + '汉' * 30 + '\n正文', encoding='utf-8')
        code, msg = self.dispatch(task=task, out=self.out())
        self.assertEqual(code, 0, msg)
        task_name = self.logs()[0]['task']
        self.assertEqual(task_name, '汉' * 20)
        self.assertEqual(render.dw(task_name), 40)

    def test_registration_exists_while_running_and_disappears_afterwards(self):
        self.fake('kimi_sleep', '0.5')
        out = self.out()
        result = []
        thread = threading.Thread(target=lambda: result.append(self.dispatch(who='app-ios', out=out)))
        thread.start()
        try:
            end = time.monotonic() + 3
            rows = []
            while time.monotonic() < end and not (rows and self.calls('kimi')):
                rows = assist.active()
                time.sleep(0.01)
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(self.calls('kimi')), 1)
            row = rows[0]
            child = self.calls('kimi')[0]
            self.assertEqual(row['pid'], child['pid'])
            self.assertEqual((row['engine'], row['dept'], row['who'], row['task']),
                             ('Kimi', 'App 开发部', 'app-ios', '第一件事'))
            self.assertEqual((row['dir'], row['out']), (str(self.work.resolve()), str(out.resolve())))
            self.assertIsInstance(row['started'], float)
            self.assertTrue((paths.assist_dir() / ('kimi-%d.json' % child['pid'])).exists())
        finally:
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result[0][0], 0, result)
        self.assertEqual(assist.active(), [])
        self.assertEqual(list(paths.assist_dir().glob('*.json')), [])

    def test_registration_is_removed_when_execution_raises(self):
        def boom(**kwargs):
            kwargs['on_start'](os.getpid())
            raise ext.ExtError('等待失败')
        with mock.patch.object(assist.ext, 'run_helper', side_effect=boom):
            code, msg = self.dispatch(out=self.out())
        self.assertNotEqual(code, 0)
        self.assertEqual(assist.active(), [])

    def test_active_cleans_dead_pid_skips_bad_files_and_never_raises(self):
        child = subprocess.Popen(['/usr/bin/python3', '-c', 'pass'])
        child.wait()
        d = paths.assist_dir()
        d.mkdir(parents=True)
        dead = d / ('kimi-%d.json' % child.pid)
        dead.write_text(json.dumps({'engine': 'Kimi', 'pid': child.pid, 'dept': '旧部门'}), encoding='utf-8')
        (d / 'bad.json').write_text('{', encoding='utf-8')
        alive = d / ('grok-%d.json' % os.getpid())
        alive.write_text(json.dumps({'engine': 'Grok', 'pid': os.getpid(), 'dept': 'App 开发部'}), encoding='utf-8')
        rows = assist.active()
        self.assertEqual([r['engine'] for r in rows], ['Grok'])
        self.assertFalse(dead.exists())
        self.assertTrue(alive.exists())
        with mock.patch.object(assist.paths, 'assist_dir', side_effect=OSError('读不了')):
            self.assertEqual(assist.active(), [])

    def test_registration_with_wrong_field_types_is_skipped_and_status_does_not_raise(self):
        from company import status
        paths.assist_dir().mkdir(parents=True)
        for i, bad in enumerate(({'engine': 'Kimi', 'pid': os.getpid(), 'dept': ['不是', '文字']},
                                 {'engine': 7, 'pid': os.getpid(), 'dept': 'App 开发部'}, ['不是对象'])):
            (paths.assist_dir() / ('kimi-%d.json' % i)).write_text(json.dumps(bad, ensure_ascii=False), encoding='utf-8')
        self.assertEqual(assist.active(), [])
        kimi = roster.by_id(roster.load(), 'kimi')
        snap = {'by_sid': {}, 'helpers': [], 'assists': [{'engine': 'Kimi', 'dept': ['不是', '文字']}]}   # 旧缓存里的坏数据
        self.assertEqual(status.of(kimi, snap, None), ('ext', ''))   # 当没有这条登记，不抛异常

    def test_registration_of_someone_elses_process_or_past_its_deadline_is_dropped(self):
        paths.assist_dir().mkdir(parents=True)
        base = {'engine': 'Kimi', 'dept': 'App 开发部', 'who': 'app', 'task': 't', 'started': time.time() - 7200}
        rows = {'kimi-1.json': dict(base, pid=1),                                         # 1 号进程是系统的：报没权限，不是我们起的外包
                'kimi-%d.json' % os.getpid(): dict(base, pid=os.getpid(), until=time.time() - 1),   # 活着，但早过了这次派活的最晚时刻
                'kimi-%d.json' % os.getppid(): dict(base, pid=os.getppid(), until=time.time() + 60)}
        for name, row in rows.items():
            (paths.assist_dir() / name).write_text(json.dumps(row, ensure_ascii=False), encoding='utf-8')
        self.assertEqual([r['pid'] for r in assist.active()], [os.getppid()])
        self.assertEqual([f.name for f in paths.assist_dir().glob('*.json')], ['kimi-%d.json' % os.getppid()])

    def test_running_registration_carries_its_deadline(self):
        self.fake('kimi_sleep', '1')
        seen = []
        real = assist._register
        with mock.patch.object(assist, '_register', side_effect=lambda r: (seen.append(dict(r)), real(r))):
            code, msg = self.dispatch(out=self.out(), timeout=7)
        self.assertEqual(code, 0, msg)
        self.assertAlmostEqual(seen[0]['until'], seen[0]['started'] + 7 * 60 + 60, delta=1)

    def test_interrupt_while_registering_still_stops_the_helper(self):
        self.fake('kimi_sleep', '60')

        started = []

        def boom(pid):
            started.append(pid)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            ext.run_helper(engine='kimi', prompt='x', cwd=str(self.work), out=str(self.out()), timeout=30, on_start=boom)
        with self.assertRaises(ProcessLookupError):
            os.kill(started[0], 0)

    def test_timeout_returns_124_kills_whole_process_group_and_logs_timeout(self):
        self.fake('kimi_sleep', '60')
        self.fake('helper_grandchild', '')
        old_minute, old_kill = assist.MINUTE, ext.KILL_AFTER
        assist.MINUTE, ext.KILL_AFTER = 0.5, 0.05
        self.addCleanup(setattr, assist, 'MINUTE', old_minute)
        self.addCleanup(setattr, ext, 'KILL_AFTER', old_kill)
        out = self.out()
        code, msg = self.dispatch(out=out, timeout=1)
        self.assertEqual(code, 124, msg)
        self.assertIn('退出码 124', msg)
        self.assertIn('超时被停掉（上限 1 分钟）', msg)
        self.assertNotIn('拆小了重跑', msg)
        row = self.calls('kimi')[0]
        grandchild = int((self.fakedir / 'kimi-grandchild.pid').read_text())
        for pid in (row['pid'], grandchild):
            end = time.monotonic() + 2
            while time.monotonic() < end:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.02)
            with self.assertRaises(ProcessLookupError, msg='pid %d 仍在' % pid):
                os.kill(pid, 0)
        self.assertEqual(self.logs()[0]['state'], 'timeout')
        self.assertEqual(assist.active(), [])

    def test_stop_group_survives_a_group_of_unreaped_zombies(self):
        # macOS：组里只剩还没被收走的僵尸时，killpg 报的是「没权限」不是「没这个进程」
        p = subprocess.Popen([sys.executable, '-c', 'pass'], start_new_session=True)
        end = time.monotonic() + 5
        while time.monotonic() < end and 'Z' not in subprocess.run(
                ['ps', '-o', 'stat=', '-p', str(p.pid)], capture_output=True, text=True).stdout:
            time.sleep(0.02)
        ext._stop_group(p)
        self.assertEqual(p.returncode, 0)

    def test_missing_helper_executable_is_not_dispatched_or_logged(self):
        os.environ['COMPANY_KIMI'] = str(self.tmp / '没有kimi')
        self.assert_refused(words=('起不来',))
        self.assertEqual(self.logs(), [])

    def test_log_write_failure_does_not_change_exit_code(self):
        paths.assist_log().mkdir(parents=True)
        code, msg = self.dispatch(out=self.out())
        self.assertEqual(code, 0, msg)
        self.assertTrue(self.out().exists())

    def test_case_setup_can_never_run_real_kimi(self):
        self.assertEqual(os.environ['COMPANY_KIMI'], str(REPO / 'tests' / 'fakes' / 'kimi'))
