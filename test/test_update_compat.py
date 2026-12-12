"""Names that update agents of earlier releases import after an online update."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import proxy_config
import proxy_web
from proxy_repair import repair_plan, root_helper, web_job


class EarlierAgentNamesTest(unittest.TestCase):
    def test_proxy_web_keeps_the_names_earlier_agents_import(self):
        # update-agent.py of v0.7.5 and earlier imports these lazily from the
        # files an online update just installed, before it restarts itself.
        expected = {
            'helper_for': root_helper.helper_for,
            'helper_state': root_helper.helper_state,
            'read_plan': repair_plan.read_plan,
            'recover_repair': web_job.recover_repair,
            'repair_job': web_job.repair_job,
            'root_owned': proxy_config.root_owned,
        }
        self.assertEqual(sorted(proxy_web.__all__), sorted(expected))
        for name, value in expected.items():
            with self.subTest(name=name):
                self.assertIs(getattr(proxy_web, name), value)


if __name__ == '__main__':
    unittest.main()
