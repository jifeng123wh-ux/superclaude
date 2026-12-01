import json
from unittest import mock

from company import org, paths
from tests.helpers import Case


class TestOrg(Case):
    def config(self, uuid='org-a', name='甲组织', kind='claude_max'):
        paths.claude_config().write_text(json.dumps({'oauthAccount': {
            'organizationUuid': uuid,
            'organizationName': name,
            'organizationType': kind,
        }}), encoding='utf-8')

    @staticmethod
    def limits(mtime=90, five=(10, 1000), week=(20, 2000)):
        return {'five': five, 'week': week, 'age': 10, 'mtime': mtime}

    def state(self):
        return json.loads(paths.org_state_file().read_text(encoding='utf-8'))

    def test_paths_are_isolated_and_org_state_lives_in_cache(self):
        self.assertEqual(paths.claude_config(), self.tmp / 'claude.json')
        self.assertEqual(paths.org_state_file(), paths.cache_dir() / 'claude-orgs.json')

    def test_current_reads_only_oauth_organization(self):
        self.config()
        self.assertEqual(org.current(), {'uuid': 'org-a', 'name': '甲组织', 'type': 'claude_max'})

    def test_current_bad_file_fields_or_uuid_is_none(self):
        self.assertIsNone(org.current())
        for content in ('{坏的', '{}', '[]',
                        '{"oauthAccount": {"organizationUuid": "org-a"}}',
                        '{"oauthAccount": {"organizationUuid": "", "organizationName": "甲", "organizationType": "x"}}',
                        '{"oauthAccount": {"organizationUuid": 3, "organizationName": "甲", "organizationType": "x"}}'):
            with self.subTest(content=content):
                paths.claude_config().write_text(content, encoding='utf-8')
                self.assertIsNone(org.current())

    def test_first_observation_only_sets_baseline(self):
        self.config()
        state = org.observe(100, self.limits())
        self.assertEqual(state['uuid'], 'org-a')
        self.assertIsNone(state['switched_at'])
        self.assertEqual(state['orgs']['org-a'], {
            'name': '甲组织', 'type': 'claude_max',
            'five': [10, 1000], 'week': [20, 2000], 'seen_at': 100,
        })
        self.assertEqual(org.observe(110, self.limits())['switched_at'], None)

    def test_only_a_real_uuid_change_is_a_switch_and_it_is_remembered(self):
        self.config()
        org.observe(100, self.limits())
        self.config(name='甲组织改名')
        state = org.observe(110, self.limits(mtime=105))
        self.assertIsNone(state['switched_at'])
        self.config(uuid='org-b', name='乙组织', kind='claude_pro')
        state = org.observe(200, self.limits(mtime=150))
        self.assertEqual(state['uuid'], 'org-b')
        self.assertEqual(state['switched_at'], 200)
        self.assertEqual(org.observe(210, self.limits(mtime=150))['switched_at'], 200)

    def test_bad_read_does_not_change_state_or_count_as_switch(self):
        self.config()
        org.observe(100, self.limits())
        before = paths.org_state_file().read_bytes()
        paths.claude_config().write_text('{坏的', encoding='utf-8')
        self.assertEqual(org.observe(200, self.limits(mtime=200, five=(99, 3000))), json.loads(before))
        self.assertEqual(paths.org_state_file().read_bytes(), before)

    def test_stale_limits_are_not_recorded_under_the_new_org(self):
        self.config()
        org.observe(100, self.limits(five=(100, 500), week=(90, 900)))
        self.config(uuid='org-b', name='乙组织')
        state = org.observe(200, self.limits(mtime=150, five=(1, 1), week=(2, 2)))
        self.assertEqual(state['orgs']['org-a']['five'], [100, 500])
        self.assertNotEqual(state['orgs']['org-b'].get('five'), [1, 1])
        state = org.observe(230, self.limits(mtime=220, five=(1, 1), week=(2, 2)))
        self.assertEqual(state['orgs']['org-b']['five'], [1, 1])
        self.assertEqual(state['orgs']['org-b']['week'], [2, 2])
        self.assertEqual(state['orgs']['org-b']['seen_at'], 230)
        self.assertEqual(state['orgs']['org-a']['five'], [100, 500])

    def test_corrupt_saved_state_only_sets_a_new_baseline(self):
        paths.cache_dir().mkdir(parents=True)
        paths.org_state_file().write_text('{坏的', encoding='utf-8')
        self.config()
        self.assertIsNone(org.observe(100, self.limits())['switched_at'])

    def test_write_failure_does_not_escape(self):
        self.config()
        with mock.patch.object(org.os, 'replace', side_effect=OSError('磁盘满了')):
            state = org.observe(100, self.limits())
        self.assertEqual(state['uuid'], 'org-a')
        self.assertIsNone(state['switched_at'])

    def test_labels_personal_orgs_and_clip_display_width(self):
        for kind, want in (('claude_max', '个人 Max'), ('claude_pro', '个人 Pro'), ('team', '个人')):
            with self.subTest(kind=kind):
                self.assertEqual(org.label({'name': "someone@example.com's Organization", 'type': kind}, 30), want)
        self.assertEqual(org.label({'name': '甲乙丙丁', 'type': 'team'}, 5), '甲乙')
        self.assertEqual(org.label({'name': 'abcdef', 'type': 'team'}, 0), '')
