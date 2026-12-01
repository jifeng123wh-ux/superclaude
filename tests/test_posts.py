import time

from company import paths, posts
from tests.helpers import Case


class TestPosts(Case):
    P = {'id': 'app-3d', 'dept': 'App 开发部', 'name': '美术'}

    def test_ensure_post_template_and_idempotent(self):
        f = posts.ensure_post(self.P)
        text = f.read_text(encoding='utf-8')
        self.assertTrue(text.startswith('# App 开发部 · 美术 的岗位文件'))
        self.assertEqual(posts.missing_sections(text), list(posts.SECTIONS))
        f.write_text(text.replace('（还没写）', '写了', 1), encoding='utf-8')
        posts.ensure_post(self.P)
        self.assertEqual(posts.missing_sections(f.read_text(encoding='utf-8')), list(posts.SECTIONS[1:]))

    def test_missing_sections_complete(self):
        text = ''.join('## %s\n有内容\n\n' % s for s in posts.SECTIONS)
        self.assertEqual(posts.missing_sections(text), [])
        self.assertEqual(posts.missing_sections(text.replace('## 下一步\n有内容', '## 下一步\n  \n')), ['下一步'])

    def test_new_report_path_unique(self):
        now = time.mktime((2026, 11, 18, 14, 5, 9, 0, 0, -1))
        a = posts.new_report_path('app-3d', now)
        self.assertEqual(a.name, '20261118-140509.md')
        self.assertFalse(a.exists()); a.write_text('做完了\n', encoding='utf-8')
        self.assertEqual(posts.new_report_path('app-3d', now).name, '20261118-140509-2.md')

    def test_new_report_path_uses_max_existing_suffix(self):
        now = time.mktime((2026, 11, 18, 14, 5, 9, 0, 0, -1))
        d = paths.reports_dir('app-3d'); d.mkdir(parents=True)
        (d / '20261118-140509-2.md').write_text('卡住了\n', encoding='utf-8')
        p = posts.new_report_path('app-3d', now)
        self.assertEqual(p.name, '20261118-140509-3.md')
        p.write_text('等验收\n', encoding='utf-8')
        self.assertEqual(posts.latest_report('app-3d')['state'], '等验收')
        (d / '20261118-140509.md').write_text('等回答\n', encoding='utf-8')
        (d / '20261118-140509-2.md').unlink()
        p = posts.new_report_path('app-3d', now)
        self.assertEqual(p.name, '20261118-140509-4.md')
        p.write_text('做完了\n', encoding='utf-8')
        self.assertEqual(posts.latest_report('app-3d')['state'], '做完了')

    def test_latest_report(self):
        self.assertIsNone(posts.latest_report('app-3d'))
        d = paths.reports_dir('app-3d'); d.mkdir(parents=True)
        (d / '20261118-090000.md').write_text('卡住了\n旧的\n', encoding='utf-8')
        (d / '20261118-140509.md').write_text('\n## 做完了 \n\n结论：改了两个文件\n证据：测试 12 个全过\n', encoding='utf-8')
        r = posts.latest_report('app-3d')
        self.assertEqual((r['ok'], r['state']), (True, '做完了'))
        self.assertIn('测试 12 个全过', r['body'])

    def test_bad_reports_are_not_done(self):
        d = paths.reports_dir('app-3d'); d.mkdir(parents=True)
        for text in ('', '   \n\n', '我把活干完了，一切顺利\n', '做完了一半\n', '完成\n'):
            (d / '20261118-150000.md').write_text(text, encoding='utf-8')
            r = posts.latest_report('app-3d')
            self.assertEqual((r['ok'], r['state']), (False, None), repr(text))

    def test_latest_report_orders_suffix_numerically_and_survives_bad_bytes(self):
        d = paths.reports_dir('app-3d'); d.mkdir(parents=True)
        (d / '20261118-140509.md').write_text('做完了\n', encoding='utf-8')
        (d / '20261118-140509-2.md').write_text('卡住了\n', encoding='utf-8')
        self.assertEqual(posts.latest_report('app-3d')['state'], '卡住了')
        (d / '20261118-160000.md').write_bytes(b'\xff\xfe\x00bad\n')
        r = posts.latest_report('app-3d')
        self.assertFalse(r['ok'])

    # —— 总审查修复 ——

    def test_first_line_decorations_are_tolerated(self):
        # M1：首尾的空白、#、*、-、BOM，结尾的句号，去掉之后恰好是四种状态之一就算对
        d = paths.reports_dir('app-3d'); d.mkdir(parents=True)
        for text, state in (('**做完了**\n', '做完了'), ('做完了。\n', '做完了'), ('﻿做完了\n', '做完了'),
                            ('- 做完了\n', '做完了'), ('## 等验收\n', '等验收'), ('卡住了.\n', '卡住了')):
            (d / '20261118-150000.md').write_text(text, encoding='utf-8')
            r = posts.latest_report('app-3d')
            self.assertEqual((r['ok'], r['state']), (True, state), repr(text))

    def test_short_time_and_described_names_count_as_reports(self):
        # 11-26 实例：App leader 的汇报叫 20261126-2025.md（只到时分），Kimi 的叫 …-150501-折行观感.md，任务栏以前都不认，那一行就停在旧汇报上
        d = paths.reports_dir('app'); d.mkdir(parents=True)
        for name, state in (('20261126-181145.md', '等验收'), ('20261126-1815.md', '做完了'), ('20261126-2025.md', '等回答'), ('README.md', '卡住了')):
            (d / name).write_text(state + '\n正文\n', encoding='utf-8')
        r = posts.latest_report('app')
        self.assertEqual((r['path'].name, r['state']), ('20261126-2025.md', '等回答'))
        (d / '20261126-2025.md').unlink()
        self.assertEqual(posts.latest_report('app')['path'].name, '20261126-1815.md')   # 18:15 排在 18:11:45 后面
        k = paths.reports_dir('kimi'); k.mkdir(parents=True)
        (k / '20261126-150501-折行观感.md').write_text('做完了\n', encoding='utf-8')
        (k / '20261126-150501.md').write_text('等验收\n', encoding='utf-8')
        self.assertEqual(posts.latest_report('kimi')['path'].name, '20261126-150501-折行观感.md')   # 同一时刻，带说明的排后面
        (k / '2026112-1505.md').write_text('卡住了\n', encoding='utf-8'); (k / '20261126-15050.md').write_text('卡住了\n', encoding='utf-8')
        self.assertEqual(posts.latest_report('kimi')['state'], '做完了')   # 日期、时间位数不对的不算

    def test_only_timestamp_named_files_are_reports(self):
        # M2：README.md、带说明后缀又不是以状态开头的（附件）不是汇报，不能把真汇报盖住
        d = paths.reports_dir('app-3d'); d.mkdir(parents=True)
        (d / '20261118-120000.md').write_text('做完了\n', encoding='utf-8')
        (d / '20261118-120000-2.md').write_text('等验收\n', encoding='utf-8')
        for name in ('README.md', '20261118-130000-附件.md', 'zz.md', '20261118-13.md'):
            (d / name).write_text('随便写的\n', encoding='utf-8')
        self.assertEqual(posts.latest_report('app-3d')['state'], '等验收')

    def test_subheadings_and_code_comments_are_content(self):
        # M3：只有「## 」开头的行是栏目边界；### 小标题、代码块里的 # 注释都算内容
        sub = ''.join('## %s\n### 第一条\n这里有内容\n\n' % s for s in posts.SECTIONS)
        self.assertEqual(posts.missing_sections(sub), [])
        code = ''.join('## %s\n```bash\n# 跑测试\npython3 -m unittest\n```\n\n' % s for s in posts.SECTIONS)
        self.assertEqual(posts.missing_sections(code), [])
        self.assertEqual(posts.missing_sections(code.replace('## 现状\n```bash\n# 跑测试\npython3 -m unittest\n```', '## 现状\n')), ['现状'])


class TestAsks(Case):
    """汇报里「## 要老板定」小节：一行一件，给「等你的事」清单用。"""

    def test_lines_under_heading_until_next_heading(self):
        body = ('做了三件事。\n\n## 要老板定\n- 发不发 1.0.9｜发 / 等｜推荐发\n\n2. 买不买域名｜买 / 不买｜推荐买\n'
                '* **新版本**名字｜A / B｜推荐 A\n\n## 证据\n- 这行不算\n')
        self.assertEqual(posts.asks(body), ['发不发 1.0.9｜发 / 等｜推荐发', '买不买域名｜买 / 不买｜推荐买', '新版本名字｜A / B｜推荐 A'])

    def test_prose_around_a_list_is_not_an_ask(self):
        # 11-26 某部门 leader 的真汇报：列表前有一句说明、后有一段补充，清单里把它们也算成了两件
        body = ('## 要老板定\n\n（网页上可以直接点选；下面一行一件）\n\n1. 走哪一套｜A / B｜A\n2. 分几档｜两档 / 三档｜两档\n\n'
                '网页里还有 8 条我自己拿的主意，不同意可以直接批注。\n\n## 证据\n')
        self.assertEqual(posts.asks(body), ['走哪一套｜A / B｜A', '分几档｜两档 / 三档｜两档'])

    def test_table_rows_are_asks_without_header_and_rule(self):
        # 11-27 App leader 的真汇报把要定的事写成表格：表头、分隔线、表前的说明都被算成了一件
        body = ('## 要老板定\n（都在拍板页，点同意或写意见）\n\n| 编号 | 要定什么 | 选项 | 推荐 |\n|---|---|:--|---|\n'
                '| 162 | 建测试组 | 我来加 / 你自己加 | 我来加 |\n| 161 | 删缓存 13 GB | 同意 / 先不删 | 同意 |\n\n## 证据\n')
        self.assertEqual(posts.asks(body), ['162｜建测试组｜我来加 / 你自己加｜我来加', '161｜删缓存 13 GB｜同意 / 先不删｜同意'])

    def test_plain_lines_count_when_there_is_no_list(self):
        self.assertEqual(posts.asks('## 要老板定\n发不发｜发 / 等｜发\n买不买｜买 / 不买｜买\n'), ['发不发｜发 / 等｜发', '买不买｜买 / 不买｜买'])

    def test_heading_variants(self):
        for head in ('## 要老板定的事', '### 要老板定（1 件）', '## 要老板定：', '**要老板定**'):
            with self.subTest(head):
                self.assertEqual(posts.asks('前面\n%s\n- 定不定\n' % head), ['定不定'])

    def test_no_section_or_says_none(self):
        for body in ('', '做完了，没什么要定的。', '## 要老板定\n无\n', '## 要老板定\n- （没有）\n\n## 证据\n- x', '正文里提到要老板定一下，但不是小节'):
            with self.subTest(body):
                self.assertEqual(posts.asks(body), [])
