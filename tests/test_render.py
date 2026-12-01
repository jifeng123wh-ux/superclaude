import json
import time

from company import paths, render, roster
from tests.helpers import Case


class TestRender(Case):
    def setUp(self):
        super().setUp(); self.doc = roster.load(); self.people = roster.people(self.doc)
        self.snap = {'at': 0, 'stale': False, 'all': [], 'by_sid': {
            '2b494d3a-ecb8-56a2-b310-fc6cd3f96c66': {'alive': True, 'busy': True, 'waiting': False, 'failed': False},
            'fef073ee-474b-5605-9d56-a3951a6df728': {'alive': True, 'busy': False, 'waiting': True, 'failed': False}}}

    def rows(self, **kw): return render.build_rows(self.people, self.snap, kw.pop('reports', {}), **kw)

    def test_row_order(self):
        kinds = [(r['kind'], r.get('text', '')) for r in self.rows(outside=2)]
        self.assertEqual(kinds[:7], [('head', ''), ('person', '总裁办公室'), ('blank', ''),
                                     ('dept', 'App 开发部'), ('person', 'leader'), ('person', 'iOS'), ('person', '美术')])
        self.assertEqual(kinds[-4:], [('blank', ''), ('outside', '任务栏以外还有 2 个在等你'), ('blank', ''), ('jump', '＋ 加人、改任务栏：跟总裁办公室说')])
        self.assertEqual([r['text'] for r in self.rows() if r['kind'] == 'outside'], ['全部会话'])   # 没人等也常驻
        self.assertEqual(self.rows()[-1]['pid'], 'zongkong')

    def test_outside_row_color_is_wait_only_when_someone_waits(self):
        for n, color in ((0, 'text'), (2, 'wait')):
            row = next(r for r in self.rows(outside=n) if r['kind'] == 'outside')
            self.assertTrue(render.render_line(row, 36, 'app', False).startswith(render.fg(color)), n)

    def test_head_counts_and_stale(self):
        self.assertEqual(self.rows()[0]['right'], '等你回话 1')
        self.assertEqual(self.rows(outside=2)[0]['right'], '等你回话 3')
        self.snap['stale'] = True
        self.assertEqual(self.rows()[0]['right'], '状态可能过期 · 等你回话 1')
        self.snap['by_sid'] = {}
        self.assertEqual(self.rows()[0]['right'], '状态可能过期')

    def test_arrow_follows_me_not_cursor(self):
        rows = self.rows(outside=1)
        for r in rows:
            if r['kind'] not in ('person', 'jump', 'outside'):
                continue
            for cur in (False, True):
                line = render.plain(render.render_line(r, 36, 'app', cur))
                self.assertEqual(line.startswith('›'), r['kind'] == 'person' and r['pid'] == 'app', (r, cur))
        self.assertTrue(any(r.get('pid') == 'app' for r in rows))
        self.assertEqual(render.dw(render.plain(render.render_line(rows[-1], 36, 'zongkong', False))), 36)

    def test_colors_by_role(self):
        by = {r['pid']: r for r in self.rows() if r['kind'] == 'person'}
        self.assertIn(render.FG['lead'], render.render_line(by['app'], 36, None, False))
        office = render.render_line(by['zongkong'], 36, None, False)
        self.assertIn(render.FG['console'], office); self.assertIn('\x1b[1m', office)
        self.assertNotIn('\x1b[1m', render.render_line(by['app-ios'], 36, None, False))       # 普通人不加粗
        self.assertNotIn(render.FG['lead'], render.render_line(by['app-ios'], 36, None, False))
        self.assertNotIn(render.FG['console'], render.render_line(by['app'], 36, None, False))

    def test_busy_dot_spins_and_wait_text(self):
        by = {r['pid']: r for r in self.rows() if r['kind'] == 'person'}
        a, b = (render.plain(render.render_line(by['app'], 36, None, False, tick=t)) for t in (0, 1))
        self.assertNotEqual(a, b); self.assertIn('在忙', a)
        self.assertIn('等回话', render.plain(render.render_line(by['app-ios'], 36, None, False)))

    def test_every_row_is_exact_width_even_when_tiny(self):
        long = dict(self.people[3], name='一个名字特别特别特别长的员工岗位名称', id='long')
        rows = render.build_rows(self.people + [long], self.snap, {}, outside=12)
        for width in (20, 28, 36, 60):
            for r in rows:
                line = render.render_line(r, width, 'app', r.get('pid') == 'app')
                if r['kind'] != 'blank':
                    self.assertEqual(render.dw(render.plain(line)), width, (width, r))
                self.assertNotIn('\n', line)

    def test_stale_head_never_overflows(self):
        self.snap['stale'] = True
        head = self.rows(outside=12)[0]
        for width in (10, 20, 36):
            self.assertEqual(render.dw(render.plain(render.render_line(head, width, None, False))), width)

    def test_window_scrolls(self):
        rows = self.rows()
        top, win = render.window(rows, 0, 6)
        self.assertEqual((top, len(win), win[-1][1]['kind']), (0, 6, 'more'))
        top, win = render.window(rows, 999, 6)
        self.assertEqual((win[0][1]['kind'], win[-1][1]['kind']), ('more', 'jump'))

    def test_bars(self):
        a = render.plain(render.bar_line('5h', 43.2, 2000, 36, 1000))
        b = render.plain(render.bar_line('Week', 99, None, 36, 1000))
        self.assertEqual((render.dw(a), render.dw(b)), (36, 36)); self.assertIn(' 43% ', a)
        self.assertEqual(a.index('█'), b.index('█'))
        self.assertIn('已重置', render.bar_line('5h', 80, 500, 36, 1000))
        self.assertEqual(render.dw(render.plain(render.bar_line('5h', None, None, 20, 1000))), 20)

    def test_claude_bar_narrow_widths_keep_percent(self):
        for width in (0, 1, 5, 10, 15, 16, 20, 28, 36):
            with self.subTest(width=width):
                line = render.plain(render.bar_line('5h', 43, 2000, width, 1000))
                self.assertEqual(render.dw(line), width)
                if width >= 10:
                    self.assertIn('43%', line)
                empty = render.plain(render.bar_line('5h', None, None, width, 1000))
                self.assertEqual(render.dw(empty), width)

    def test_read_limits_missing_or_broken(self):
        self.assertEqual(render.read_limits()['five'], (None, None))
        paths.usage_file().write_text('{坏的', encoding='utf-8')
        self.assertEqual(render.read_limits()['week'], (None, None))
        paths.usage_file().write_text(json.dumps({'rate_limits': {'five_hour': {'used_percentage': 21, 'resets_at': 2000}, 'seven_day': {'used_percentage': 38, 'resets_at': 9000}}}), encoding='utf-8')
        self.assertEqual((render.read_limits()['five'], render.read_limits()['week']), ((21, 2000), (38, 9000)))

    def test_read_limits_also_returns_file_mtime(self):
        paths.usage_file().write_text(json.dumps({'rate_limits': {}}), encoding='utf-8')
        self.assertEqual(render.read_limits()['mtime'], paths.usage_file().stat().st_mtime)
        paths.usage_file().unlink()
        self.assertIsNone(render.read_limits()['mtime'])

    def test_deeply_nested_claude_cache_does_not_raise(self):
        paths.usage_file().write_text('[' * 100000, encoding='utf-8')
        lim = render.read_limits()
        self.assertEqual((lim['five'], lim['week']), ((None, None), (None, None)))

    def test_huge_finite_percentage_is_clamped(self):
        line = render.plain(render.bar_line('5h', 1e308, None, 36, 1000))
        self.assertEqual(render.dw(line), 36)
        self.assertIn('100%', line)

    def test_read_limits_bad_types_mean_no_data(self):
        # M6：额度文件里的数值类型不对，转成数字；转不了当没有数据；画额度条不能抛
        paths.usage_file().write_text(json.dumps({'rate_limits': {
            'five_hour': {'used_percentage': '43', 'resets_at': '明天'},
            'seven_day': {'used_percentage': [1], 'resets_at': 9000}}}), encoding='utf-8')
        lim = render.read_limits()
        self.assertEqual((lim['five'], lim['week']), ((43, None), (None, 9000)))
        for key in ('five', 'week'):
            self.assertEqual(render.dw(render.plain(render.bar_line('5h', *lim[key], 36, 1000))), 36)
        self.assertIn('暂无数据', render.bar_line('Week', *lim['week'], 36, 1000))


class TestOrgRender(Case):
    def org_state(self, five=(10, None), week=(100, 2000), switched_at=100, both=True):
        orgs = {'b': {'name': '乙组织', 'type': 'claude_max', 'five': [0, None], 'week': [0, None], 'seen_at': 90}}
        if both:
            orgs['a'] = {'name': '甲组织', 'type': 'claude_pro', 'five': list(five), 'week': list(week), 'seen_at': 80}
        return {'uuid': 'b', 'name': '乙组织', 'type': 'claude_max', 'switched_at': switched_at, 'orgs': orgs}

    @staticmethod
    def limits(mtime=100):
        return {'five': (1, None), 'week': (2, None), 'age': 1, 'mtime': mtime}

    def test_one_org_is_character_for_character_the_old_layout(self):
        lim = self.limits()
        old = ['', render.bar_line('5h', *lim['five'], 36, 1000), render.bar_line('Week', *lim['week'], 36, 1000)]
        self.assertEqual(render.claude_lines(lim, 36, 1000, org_state=self.org_state(both=False)), old)
        notice = render.fg('hot') + render.pad(' 别的事', 36)
        self.assertEqual(render.claude_lines(lim, 36, 1000, '别的事', self.org_state(both=False))[0], notice)

    def test_two_orgs_put_current_name_on_existing_notice_row(self):
        lines = render.claude_lines(self.limits(), 36, 1000, org_state=self.org_state())
        self.assertEqual(len(lines), 4)
        self.assertIn('Claude · 乙组织（待刷新）', render.plain(lines[0]))
        lines = render.claude_lines(self.limits(mtime=101), 36, 1000, org_state=self.org_state())
        self.assertIn('Claude · 乙组织', render.plain(lines[0]))
        self.assertNotIn('待刷新', render.plain(lines[0]))
        lines = render.claude_lines(self.limits(), 36, 1000, '别的事', self.org_state())
        self.assertIn('别的事', lines[0])
        self.assertNotIn('Claude', lines[0])

    def test_other_org_week_summary(self):
        reset = 1764550800   # 本机时区格式由 time.strftime 生成，不断言时区换算
        lines = render.claude_lines(self.limits(), 60, reset - 60, org_state=self.org_state(week=(100, reset)))
        want = '另一个 甲组织：周 100%% · %s 重置' % time.strftime('%m-%d %H:%M', time.localtime(reset))
        self.assertEqual(render.plain(lines[-1]).strip(), want)
        self.assertIn(render.fg('dim'), lines[-1])

    def test_other_org_week_reset_has_passed(self):
        reset = 1764550800
        lines = render.claude_lines(self.limits(), 60, reset + 1, org_state=self.org_state(week=(100, reset)))
        self.assertEqual(render.plain(lines[-1]).strip(), '另一个 甲组织：周额度已重置')

    def test_other_org_hot_five_hour_takes_priority(self):
        week_reset, five_reset = 1764550800, 1764554400
        state = self.org_state(five=(100, five_reset), week=(100, week_reset))
        lines = render.claude_lines(self.limits(), 60, week_reset + 1, org_state=state)
        want = '另一个 甲组织：5h 100%% · %s 重置' % time.strftime('%H:%M', time.localtime(five_reset))
        self.assertEqual(render.plain(lines[-1]).strip(), want)


    def test_other_org_line_drops_name_then_suffix_when_narrow(self):
        # 任务栏很窄：先不写名字，再省「重置」两个字；任何宽度都不超宽、不把名字截成半个
        now = 1000000.0
        reset = now + 3 * 86400
        state = {'uuid': 'B', 'name': '乙组织', 'type': 'claude_team', 'switched_at': None,
                 'orgs': {'A': {'name': 'Acme Example Org Technology', 'type': 'claude_team', 'five': [10, now + 60], 'week': [100, reset], 'seen_at': now},
                          'B': {'name': '乙组织', 'type': 'claude_team', 'five': [None, None], 'week': [None, None], 'seen_at': None}}}
        stamp = time.strftime('%m-%d %H:%M', time.localtime(reset))
        self.assertEqual(render.plain(render.other_org_line(state, 70, now)).rstrip(), ' 另一个 Acme Example Org Technology：周 100%% · %s 重置' % stamp)
        self.assertEqual(render.plain(render.other_org_line(state, 36, now)).rstrip(), ' 另一个：周 100%% · %s 重置' % stamp)
        self.assertEqual(render.plain(render.other_org_line(state, 31, now)).rstrip(), ' 另一个：周 100%% · %s' % stamp)
        for width in range(1, 80):
            self.assertLessEqual(render.dw(render.plain(render.other_org_line(state, width, now))), width)

    def test_two_org_lines_never_raise_or_overflow_narrow_widths(self):
        for width in (0, 1, 5, 10, 15, 16, 20, 28, 36):
            with self.subTest(width=width):
                lines = render.claude_lines(self.limits(), width, 1000, org_state=self.org_state())
                self.assertEqual([render.dw(render.plain(line)) for line in lines], [width] * 4)


KIMI = {"fetched_at": 1794996030.49, "usage": {
    "weekly": None,
    "five_hour": {"label": "5h limit", "used": 0, "limit": 0, "percent": 0, "reset": "2026-11-18T13:55:27Z"},
    "month": {"label": "Monthly limit", "used": 0, "limit": 0, "percent": 4, "reset": "2026-12-17T00:00:00Z"}}, "failures": 0}

NOW = KIMI['fetched_at'] + 60    # 缓存刚写完一分钟


def stamp(ts):
    """标题里的更新时刻，按本机时区。"""
    return time.strftime('%m-%d %H:%M', time.localtime(ts))


class TestHelperLimits(Case):
    def put(self, doc):
        paths.kimi_usage_file().write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding='utf-8')

    def kimi(self, now=NOW):
        return render.read_helper_limits(now)['kimi']

    def lines(self, width=36, now=NOW):
        return [render.plain(x) for x in render.helper_lines(render.read_helper_limits(now), width, now)]

    def test_claude_labels_english_and_aligned(self):
        a = render.plain(render.bar_line('5h', 34, 2000, 36, 1000))
        b = render.plain(render.bar_line('Week', 56, 9000, 36, 1000))
        self.assertTrue(a.startswith(' 5h ') and b.startswith(' Week '))
        self.assertNotIn('5小时', a + b); self.assertNotIn('本周', a + b)
        self.assertEqual((a.index('█'), a.index('%')), (b.index('█'), b.index('%')))

    def test_real_kimi_file(self):
        self.put(KIMI)
        self.assertEqual(render.read_helper_limits(NOW),
                         {'grok': None, 'kimi': {'pools': [('5h', 0), ('Month', 4)], 'at': KIMI['fetched_at']}})
        lines = self.lines()
        self.assertEqual([render.dw(x) for x in lines], [36] * 4)
        self.assertIn('Grok', lines[1]); self.assertIn('Kimi ' + stamp(KIMI['fetched_at']), lines[1])
        self.assertEqual(lines[0], ' ' + '─' * 34 + ' ')
        self.assertTrue('暂无数据' in lines[2] and '5h' in lines[2] and '0%' in lines[2], lines[2])
        self.assertTrue('Month' in lines[3] and '4%' in lines[3] and 'Week' not in lines[3], lines[3])
        self.assertEqual(render.dw(lines[2][:lines[2].index('5h')]), render.dw(lines[3][:lines[3].index('Month')]))
        self.assertIn(render.BOLD, render.helper_lines(render.read_helper_limits(NOW), 36, NOW)[1])

    def test_grok_file_fills_left_half_with_week_and_time(self):
        self.put(KIMI)
        paths.cache_dir().mkdir(parents=True, exist_ok=True)
        paths.grok_usage_file().write_text(json.dumps(
            {'fetched_at': NOW - 60, 'usage': {'weekly': {'percent': 30, 'reset': '2026-12-01T06:48:00Z'}}}), encoding='utf-8')
        self.assertEqual(render.read_helper_limits(NOW)['grok'], {'pools': [('Week', 30)], 'at': NOW - 60})
        lines = self.lines()
        self.assertEqual([render.dw(x) for x in lines], [36] * 4)
        self.assertIn('Grok ' + stamp(NOW - 60), lines[1][:18])
        self.assertNotIn('暂无数据', lines[2])
        self.assertTrue('Week' in lines[2][:18] and '30%' in lines[2][:18], lines[2])
        self.assertEqual(lines[3][:18].strip(), '')
        # 过了重置时刻归零，和 Kimi 一个规矩
        self.assertEqual(render.read_helper_limits(render._utc('2026-12-01T07:00:00Z'))['grok']['pools'], [('Week', 0)])

    def test_weekly_wins_over_month(self):
        doc = json.loads(json.dumps(KIMI)); doc['usage']['weekly'] = dict(doc['usage']['five_hour'], percent=30)
        self.put(doc)
        self.assertEqual(self.kimi()['pools'], [('5h', 0), ('Week', 30)])
        self.assertNotIn('Month', self.lines()[3])

    def test_month_only_leaves_second_row_empty(self):
        doc = json.loads(json.dumps(KIMI)); doc['usage']['five_hour'] = None
        self.put(doc)
        self.assertEqual(self.kimi()['pools'], [('Month', 4)])
        self.assertTrue('Month' in self.lines()[2] and self.lines()[3].strip() == '')

    def test_missing_key_or_bad_percent_means_no_pool(self):
        doc = json.loads(json.dumps(KIMI)); del doc['usage']['month']; doc['usage']['five_hour']['percent'] = 'abc'
        self.put(doc)
        self.assertIsNone(self.kimi())

    def test_broken_files_say_no_data_and_never_raise(self):
        bad = {'usage': {'weekly': None, 'five_hour': None, 'month': None}}
        for name, content in (('不存在', None), ('坏 JSON', '{坏的'), ('是列表', '[]'), ('usage 是字符串', '{"usage": "x"}'),
                              ('三个池都是 null', bad), ('percent 是 abc', {'usage': {'month': {'percent': 'abc'}}})):
            with self.subTest(name):
                if content is not None:
                    self.put(content)
                self.assertIsNone(self.kimi())
                lines = self.lines()
                self.assertEqual([render.dw(x) for x in lines], [36] * 4)
                self.assertIn('暂无数据', lines[2])
                self.assertIn('Kimi', lines[1])

    def test_past_reset_shows_zero(self):
        doc = json.loads(json.dumps(KIMI)); doc['usage']['five_hour']['percent'] = 80
        self.put(doc)
        self.assertEqual(self.kimi(now=NOW)['pools'][0], ('5h', 80))
        # 5h 重置时刻 13:55:27Z 之后、月重置 12-17 之前：5h 归零，Month 照旧
        after = render._utc('2026-11-18T14:00:00Z')
        self.assertEqual(render.read_helper_limits(after)['kimi']['pools'], [('5h', 0), ('Month', 4)])
        self.assertEqual(render.read_helper_limits(render._utc('2026-12-18T00:00:00Z'))['kimi']['pools'], [('5h', 0), ('Month', 0)])

    def test_title_says_when_cache_was_updated_not_old(self):
        # 老板 11-19：不要写「旧」，直接写什么时候更新的。不管新旧都写
        for age in (60, 7 * 3600, 3 * 86400):
            with self.subTest(age=age):
                at = NOW - age
                self.put(dict(KIMI, fetched_at=at))
                title = self.lines()[1]
                self.assertIn('Kimi ' + stamp(at), title)
                self.assertNotIn('旧', title)
                self.assertEqual(render.dw(title), 36)

    def test_title_without_fetched_at_is_plain(self):
        doc = dict(KIMI); del doc['fetched_at']
        self.put(doc)
        self.assertIsNone(self.kimi()['at'])
        self.assertEqual(self.lines()[1][18:].strip(), 'Kimi')

    def test_absurd_fetched_at_does_not_raise(self):
        for bad in (1e30, -1e30, float('inf')):
            with self.subTest(bad=bad):
                self.put(json.dumps(dict(KIMI, fetched_at=bad)))
                self.assertEqual(self.lines()[1][18:].strip(), 'Kimi')

    def test_huge_integer_in_the_file_does_not_raise(self):
        # 文件是别的程序写的：几百位的整数 json 读得进来，转小数时溢出，不能让任务栏跟着崩（Kimi 11-19 审出来的）
        self.put(json.dumps(dict(KIMI, fetched_at=10 ** 400)))
        self.assertEqual(self.lines()[1][18:].strip(), 'Kimi')

    def test_narrow_title_drops_the_time_whole(self):
        # 窄到放不下时刻就整个不写，不留半截（「Kimi 11-」比不写更糟）
        self.put(KIMI)
        full = 'Kimi ' + stamp(KIMI['fetched_at'])
        for width in (20, 24, 28, 34, 35, 36, 60):
            with self.subTest(width=width):
                title = self.lines(width)[1]
                self.assertEqual(render.dw(title), width)
                self.assertIn(title[width // 2:].strip(), ('Kimi', full))
        self.assertEqual(self.lines(34)[1][17:].strip(), 'Kimi')     # 右半 16 列，放不下 1 + 16
        self.assertEqual(self.lines(36)[1][18:].strip(), full)       # 右半 17 列，正好

    def test_last_column_is_blank(self):
        self.put(KIMI)
        for width in (20, 28, 36, 60):
            for x in self.lines(width):
                self.assertTrue(x.endswith(' '), (width, x))
        self.assertTrue(self.lines(36)[3].rstrip().endswith('4%'))

    def test_deeply_nested_cache_does_not_raise(self):
        self.put('[' * 100000)
        self.assertIsNone(self.kimi())

    def test_percent_survives_narrow_widths(self):
        self.put(KIMI)
        for width in (20, 24, 28, 36, 60):
            with self.subTest(width=width):
                lines = self.lines(width)
                self.assertIn('0%', lines[2][width // 2:]); self.assertIn(' 4%', lines[3][width // 2:])
                self.assertEqual([render.dw(x) for x in lines], [width] * 4)
                self.assertTrue(all(x.endswith(' ') for x in lines))
        self.assertIn('5h    ░░░░░   0% ', self.lines(36)[2])

    def test_width_always_exact(self):
        for doc in (None, KIMI):
            if doc: self.put(doc)
            for width in (20, 28, 36, 60, 7):
                with self.subTest(width=width, doc=bool(doc)):
                    self.assertEqual([render.dw(x) for x in self.lines(width)], [width] * 4)
