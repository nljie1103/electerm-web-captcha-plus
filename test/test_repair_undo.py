"""A repair that fails, with the root helper itself (scripts/proxy-root.py) on
temporary site files: what may be said afterwards, and what the next run finds.

test_repair_acceptance.py has the two jobs and sites that answer for real;
test_proxy_helper.py has the helper's own journal, backups and digests, with Nginx
replaced. Here they work together, because a helper that undoes its own change may
fail at that too, and only its journal says so.
"""

import contextlib
import functools
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'test')]

import docker_agent
import test_proxy_helper as helper_fixture
import test_repair_acceptance as acceptance
from manager import common
from proxy_repair import docker_job, repair_plan, root_helper, verification, web_job
from test_repair_acceptance import NAMES, ORIGINAL, TOKEN, docker_host, job_errors

FAILED, WORKS = False, True


def site(name, extra=''):
    """A site file of this name; extra goes into its location."""
    text = helper_fixture.SITE.replace('fixture.example', name)
    return text.replace('location / {\n', 'location / {\n' + extra)


class Killed(BaseException):
    pass


class RealHelper:
    """For a host of test_repair_acceptance: proxy-root.py on its two sites."""

    def attach(self, case):
        rig = helper_fixture.HelperTests()
        rig.setUp()
        case.addCleanup(rig.doCleanups)
        self.root, self.pending = rig.helper, rig.home / 'pending.json'
        enabled = rig.conf_dir / 'sites-enabled'
        (enabled / 'electerm').unlink()
        self.files = {name: enabled / name for name in (*NAMES, 'unrelated.example')}
        for name, path in self.files.items():
            path.write_text(site(name))
            path.chmod(0o640)
        self.helper_plan = {**rig.plan, 'domain': NAMES[0], 'config': str(self.files[NAMES[0]])}
        self.helper_plan['sites'] = [[name, str(self.files[name])] for name in NAMES]
        self.line = helper_fixture.pc.include_line(rig.private / (rig.home.name + '.conf'))
        # Each reload takes the next answer; the last one stays. The same for what
        # is made of the answers of inspect.
        self.reloads, self.reloaded = [WORKS], 0
        self.inspections = []
        self.busy = False
        # {operation: what happens right after it}, once.
        self.after = {}
        replaced = patch.object(rig.helper, 'reload_master', self.reload)
        replaced.start()
        case.addCleanup(replaced.stop)
        return self

    def reload(self, *_):
        self.reloaded += 1
        if not (self.reloads.pop(0) if len(self.reloads) > 1 else self.reloads[0]):
            raise self.root.Failure('nginx-unavailable')

    def helper(self, helper, action, admin=False):
        """root_helper.helper_call, with what the helper's main() does."""
        self.calls.append(action)
        try:
            if action == 'status':
                return json.dumps({'protocol': 2, 'pending': self.pending.exists()})
            if action == 'inspect':
                report = self.root.inspect(self.helper_plan)
                change = self.inspections.pop(0) if self.inspections else None
                return json.dumps(change(report) if change else report)
            if action == 'check':
                self.root.nginx_tree(self.helper_plan)
            else:
                getattr(self.root, action)(self.helper_plan)
            return ''
        except self.root.Failure as exc:
            raise root_helper.HelperFailed('Web repair helper: ' + exc.code, exc.code) from exc
        finally:
            self.after.pop(action, lambda: None)()

    def proved(self):
        return [name for name in NAMES if self.line in self.files[name].read_text()]

    def healthy(self, *args):
        self.services.append('health')
        if self.leaves == 'service':
            raise job_errors.JobError('health-check-failed')

    @contextlib.contextmanager
    def lock(self, *_):
        if self.busy:
            raise job_errors.JobError('installer-busy')
        yield

    def restarts(self):
        return [name for name in self.services if name in ('stop', 'restart')]

    def killed(self, case, operation='apply'):
        """Nothing of the job runs any more after this operation of the helper."""

        def die(*_):
            raise Killed

        self.after[operation] = die
        # Nor does what the job would do about it.
        with patch.object(web_job.undo, 'Undo', die), patch.object(
            web_job.undo, 'conclude', die
        ), case.assertRaises(Killed):
            self.repair()
        case.assertTrue(self.journal().exists())

    def restarted(self):
        """The host task service starts again and finds the journal: 'recovered'
        or 'completed', or the code it failed with."""
        found, run = [], self.run
        self.run = lambda: found.append(self.recover())
        try:
            code = self.repair()
        finally:
            self.run = run
        return found[0] if found else code


class Source(RealHelper, acceptance.SourceHost):
    def journal(self):
        return self.settings / web_job.JOURNAL

    def replaced(self):
        # .env as an earlier run left it, or somebody else.
        text = self.trust.read_text()
        plan_file = self.settings / 'proxy-repair.json'
        plan_file.chmod(0o600)
        return (
            *super().replaced(),
            (common, 'operation_lock', self.lock),
            (repair_plan, 'live_env', lambda *a: (self.trust, text, acceptance.parse(text), 5577)),
        )

    def trusted(self):
        return TOKEN in self.trust.read_text()

    def command(self):
        return ['source', 'upgrade', '--host', str(self.host), '--systemd', 'fixture.service']

    def recover(self):
        return web_job.recover_repair(self.settings, self.command())

    def service(self, queue):
        update_agent = docker_agent.update_agent
        return update_agent.after_interruption(queue, self.settings, self.command())


class Docker(RealHelper, acceptance.DockerHost):
    def attach(self, case):
        (self.folder / 'x').mkdir()
        (self.folder / 'x/helper').touch()
        return super().attach(case)

    def journal(self):
        return self.folder / 'journal'

    def replaced(self):
        return (
            *super().replaced(),
            (common, 'operation_lock', self.lock),
            (root_helper, 'ROOT', self.folder),
            (docker_host, 'read_private', lambda path: path.read_text() if path.exists() else None),
        )

    def trusted(self):
        return self.trust.exists() and TOKEN in self.trust.read_text()

    def deployment(self):
        return SimpleNamespace(home=self.folder, cmd=['docker', 'compose'], service='web')

    def recover(self):
        return docker_job.recover(self.deployment())

    def service(self, folder):
        queue = SimpleNamespace(
            lstat=lambda name: (folder / name).exists() or None,
            unlink=lambda name: (folder / name).unlink(missing_ok=True),
        )
        return docker_agent.after_interruption(queue, self.deployment())


def on(*kinds):
    """Runs a test once for each kind of deployment, with what makes a new host of it."""

    def decorate(test):
        @functools.wraps(test)
        def run(self):
            for kind in kinds:
                with self.subTest(host=kind.__name__):
                    test(self, lambda kind=kind: self.host(kind))

        return run

    return decorate


both = on(Source, Docker)


class Case(acceptance.Hosts):
    def host(self, kind):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return kind(Path(folder.name), self.sites).attach(self)

    def repaired(self, host):
        """The trust is right since an earlier repair, and one site has lost its
        proof since, as when a panel writes it again."""
        self.assertEqual(host.repair(), 'kept')
        host.record = verification.load(host.settings)
        host.files[NAMES[1]].write_text(site(NAMES[1]))
        host.calls.clear()
        host.services.clear()
        host.reloaded = 0
        return host

    def rolled_back(self, host, code):
        record, repair, line = self.last(host)
        self.assertEqual((repair['result'], repair['code']), ('failed', code))
        self.assertIn('失败，已回滚', line)
        self.assertNotIn('cause', repair)
        self.assertFalse(host.journal().exists(), 'nothing is left for a later run')
        self.assertFalse(host.pending.exists())
        self.assertEqual(record['full'], host.record['full'])

    def not_rolled_back(self, host, cause, code='rollback-incomplete'):
        record, repair, line = self.last(host)
        self.assertEqual((repair['result'], repair['code']), ('failed', code))
        self.assertIn('未完全撤销', line)
        self.assertNotIn('已回滚', line)
        # Why it failed in the first place, on record and where it ran.
        self.assertEqual(repair['cause'], cause)
        self.assertIn(cause, line)
        self.assertTrue(host.journal().exists(), 'the next run needs it')
        self.assertEqual(record['full'], host.record['full'])


class FailedReloads(Case):
    """proxy-root.py apply undoes its own change when Nginx does not reload, and
    that may fail as well."""

    @both
    def test_none(self, new):
        host = new()
        self.assertEqual(host.repair(), 'kept')
        self.assertEqual(host.calls, ['check', 'inspect', 'apply', 'commit'])
        self.assertEqual(host.proved(), list(NAMES))
        self.assertFalse(host.pending.exists() or host.journal().exists())

    @both
    def test_one_is_undone_by_the_helper_and_found_undone(self, new):
        host = new()
        before = host.state()
        host.reloads = [FAILED, WORKS]
        self.assertEqual(host.repair(), 'nginx-unavailable')
        self.assertEqual(host.calls, ['check', 'inspect', 'apply', 'inspect'])
        self.assertEqual(host.state(), before)
        self.assertEqual(host.restarts(), [], 'the service was not involved')
        self.rolled_back(host, 'nginx-unavailable')

    @both
    def test_two_are_no_rollback_and_the_next_run_completes_it(self, new):
        for again in ('restarted', 'repair'):
            host = new()
            before = host.state()
            host.reloads = [FAILED, FAILED, WORKS]
            self.assertEqual(host.repair(), 'rollback-incomplete')
            self.assertTrue(host.pending.exists())
            # The helper has just failed at it: not made to try blindly again.
            self.assertEqual(host.calls, ['check', 'inspect', 'apply', 'inspect'])
            self.assertEqual((host.reloaded, host.restarts()), (2, []))
            self.not_rolled_back(host, 'nginx-unavailable')
            self.assertIn('最初的失败： nginx-unavailable (JobError)', host.said)
            self.assertIn('未撤销或无法确认： 回滚后 Nginx 的修改仍然存在', host.said)
            host.calls.clear()
            if again == 'repair':
                self.assertEqual(host.repair(), 'kept')
                self.assertEqual(host.proved(), list(NAMES))
                self.assertFalse(host.pending.exists() or host.journal().exists())
                self.assertEqual(self.last(host)[1]['result'], 'completed')
            else:
                self.assertEqual(host.restarted(), 'recovered')
                self.assertEqual(host.state(), before)
                self.assertEqual(host.restarts(), [], 'its trust was never changed')
                self.rolled_back(host, 'nginx-unavailable')
            self.assertEqual(host.calls.count('rollback'), 1)

    @both
    def test_more_are_never_called_a_rollback(self, new):
        host = new()
        host.reloads = [FAILED]
        for run in (host.repair, host.restarted, host.repair):
            self.assertEqual(run(), 'rollback-incomplete')
            self.assertTrue(host.pending.exists())
            self.not_rolled_back(host, 'nginx-unavailable')
        host.reloads = [WORKS]
        self.assertEqual(host.repair(), 'kept')

    @both
    def test_the_same_where_the_trust_was_right_before(self, new):
        host = self.repaired(new())
        before = host.state()
        host.reloads = [FAILED, WORKS]
        self.assertEqual(host.repair(), 'nginx-unavailable')
        self.assertEqual((host.state(), host.proved()), (before, [NAMES[0]]))
        self.rolled_back(host, 'nginx-unavailable')
        host.reloads = [FAILED, FAILED, WORKS]
        self.assertEqual(host.repair(), 'rollback-incomplete')
        self.not_rolled_back(host, 'nginx-unavailable')
        self.assertEqual(host.restarted(), 'recovered')
        self.assertEqual((host.state(), host.proved()), (before, [NAMES[0]]))
        self.assertEqual(host.restarts(), [])
        self.rolled_back(host, 'nginx-unavailable')


class NotItsOwn(Case):
    """What others did is neither undone nor claimed."""

    @both
    def test_a_site_edited_since_stays_as_it_is(self, new):
        host = new()
        host.reloads = [FAILED, FAILED, WORKS]
        self.assertEqual(host.repair(), 'rollback-incomplete')
        edited = site(NAMES[1], '        # mine\n')
        host.files[NAMES[1]].write_text(edited)
        for run in (host.repair, host.restarted):
            self.assertEqual(run(), 'site-edited')
            self.assertEqual(host.files[NAMES[1]].read_text(), edited)
            self.assertTrue(host.pending.exists())
            self.not_rolled_back(host, 'nginx-unavailable', 'site-edited')
        # What docs/install.md says for a file that is to stay like that.
        host.pending.unlink()
        self.assertEqual(host.repair(), 'kept')
        self.assertEqual(host.proved(), list(NAMES))
        self.assertIn('# mine', host.files[NAMES[1]].read_text())

    @both
    def test_what_an_earlier_repair_left_pending(self, new):
        host = new()
        host.root.apply(host.helper_plan)
        before, journal = host.state(), host.pending.read_bytes()
        self.assertEqual(host.repair(), 'repair-pending')
        self.assertEqual(host.calls, ['check', 'inspect'])
        self.assertEqual((host.state(), host.pending.read_bytes()), (before, journal))
        line = self.last(host)[2]
        self.assertIn('未完全撤销', line)
        self.assertNotIn('已回滚', line)
        # Both things the code advises work.
        self.assertEqual(host.restarted(), 'recovered')
        self.assertEqual((host.proved(), host.restarts()), ([], []))
        self.rolled_back(host, 'interrupted')
        host.root.apply(host.helper_plan)
        self.assertEqual(host.repair(), 'repair-pending')
        self.assertEqual(host.repair(), 'kept')
        self.assertFalse(host.pending.exists() or host.journal().exists())

    @both
    def test_one_that_comes_in_between(self, new):
        host = new()
        host.after['inspect'] = lambda: host.root.apply(host.helper_plan)
        self.assertEqual(host.repair(), 'repair-pending')
        self.assertEqual(host.calls, ['check', 'inspect', 'apply'])
        self.assertEqual((host.proved(), host.pending.exists()), (list(NAMES), True))
        self.assertNotIn('已回滚', self.last(host)[2])

    @both
    def test_a_trust_that_somebody_changed_during_the_repair(self, new):
        host = new()
        theirs = 'PLUS_LOGIN_IP_SOURCE=direct\n'
        host.answers[NAMES[1]] = ('204', '500')
        real = host.request

        # After the repair wrote it, and before it would be put back.
        def request(*args, **options):
            if host.trusted():
                host.trust.write_text(theirs)
            return real(*args, **options)

        host.request = request
        self.assertEqual(host.repair(), 'rollback-incomplete')
        self.assertEqual((host.trust.read_text(), host.proved()), (theirs, []))
        self.not_rolled_back(host, 'proof-http-error')
        self.assertIn('回滚后代理信任与修复前不同', host.said)
        self.assertEqual(host.restarted(), 'rollback-incomplete')
        self.assertEqual(host.trust.read_text(), theirs)
        self.not_rolled_back(host, 'proof-http-error')

    @on(Source)
    def test_other_lines_of_env_are_not_the_repairs(self, new):
        host = new()
        # Right after apply, so that the repair never writes .env itself.
        host.after['apply'] = lambda: host.trust.write_text(ORIGINAL + 'EXTRA=1\n')
        self.assertEqual(host.repair(), 'host-config-changed')
        self.assertEqual(host.trust.read_text(), ORIGINAL + 'EXTRA=1\n')
        self.rolled_back(host, 'host-config-changed')

    @both
    def test_a_new_repair_starts_from_later_edits(self, new):
        host = new()
        host.reloads = [FAILED, FAILED, WORKS]
        self.assertEqual(host.repair(), 'rollback-incomplete')
        source = isinstance(host, Source)
        host.trust.write_text(ORIGINAL + 'EXTRA=1\n' if source else 'token of somebody\n')
        self.assertEqual(host.repair(), 'kept')
        self.assertEqual((host.proved(), host.trusted()), (list(NAMES), True))
        self.assertFalse(host.journal().exists())
        if source:
            self.assertIn('EXTRA=1', host.trust.read_text())


class NothingWritten(Case):
    @both
    def test_a_refusal_of_apply_keeps_its_reason(self, new):
        host = new()
        before = host.state()
        # The administrator authorized another file than serves the domain now.
        host.helper_plan['sites'][1][1] = str(host.files['unrelated.example'])
        self.assertEqual(host.repair(), 'nginx-site-changed')
        self.assertEqual(host.calls, ['check', 'inspect', 'apply', 'inspect'])
        self.assertEqual(host.state(), before)
        self.rolled_back(host, 'nginx-site-changed')

    @both
    def test_an_end_before_apply_says_that_nothing_was_changed(self, new):
        host = new()
        writable = host.files[NAMES[1]].parent / 'writable'
        writable.write_text('# x\n')
        writable.chmod(0o666)
        self.assertEqual(host.repair(), 'nginx-tree-untrusted')
        self.assertEqual((host.calls, host.services), (['check'], []))
        line = self.last(host)[2]
        self.assertIn('失败，未作更改', line)
        self.assertNotIn('回滚', line)
        self.assertFalse(host.journal().exists())


def refuses(code):
    """An answer of inspect that is none."""

    def change(report):
        raise root_helper.HelperFailed('Web repair helper: ' + code, code)

    return change


def without(name):
    """One that leaves this domain out."""
    return lambda report: {**report, 'sites': [s for s in report['sites'] if s['domain'] != name]}


class EvidenceOfTheSites(Case):
    @both
    def test_an_undo_that_cannot_be_looked_at_is_not_confirmed(self, new):
        host = new()
        before = host.state()
        host.reloads, host.inspections = [FAILED, WORKS], [None, refuses('helper-busy')]
        self.assertEqual(host.repair(), 'rollback-incomplete')
        self.assertEqual(host.state(), before)
        self.not_rolled_back(host, 'nginx-unavailable')
        self.assertEqual(host.restarted(), 'recovered')
        self.rolled_back(host, 'nginx-unavailable')

    @both
    def test_a_domain_that_is_not_named_again_is_not_as_before(self, new):
        host = self.repaired(new())
        name = NAMES[1]
        before = host.files[name].read_text()
        host.answers[name] = ('204', '500')
        # Its change is still there, which the answer leaves out.
        written = []
        host.after['apply'] = lambda: written.append(host.files[name].read_text())
        host.after['rollback'] = lambda: host.files[name].write_text(written[0])
        host.inspections = [None, without(name)]
        self.assertEqual(host.repair(), 'rollback-incomplete')
        self.assertEqual(host.proved(), list(NAMES))
        self.not_rolled_back(host, 'proof-http-error')
        self.assertIn('回滚后修复器没有再次报告每个站点', host.said)
        # Nor is it for a later run: what was before is on record.
        self.assertEqual(host.restarted(), 'rollback-incomplete')
        self.not_rolled_back(host, 'proof-http-error')
        host.files[name].write_text(before)
        self.assertEqual(host.restarted(), 'recovered')
        self.rolled_back(host, 'proof-http-error')

    @both
    def test_any_domain_left_out_counts(self, new):
        for name in NAMES:
            host = new()
            host.answers[NAMES[1]] = ('204', '500')
            host.inspections = [None, without(name)]
            self.assertEqual(host.repair(), 'rollback-incomplete')
            self.not_rolled_back(host, 'proof-http-error')

    @both
    def test_a_complete_answer_is_believed(self, new):
        for host in (new(), self.repaired(new())):
            before = host.state()
            host.answers[NAMES[1]] = ('204', '500')
            self.assertEqual(host.repair(), 'proof-http-error')
            self.assertEqual(host.state(), before)
            self.rolled_back(host, 'proof-http-error')

    @both
    def test_an_earlier_helper_can_only_say_whether_something_is_pending(self, new):
        for reloads, code in (
            ([FAILED, WORKS], 'nginx-unavailable'),
            ([FAILED, FAILED, WORKS], 'rollback-incomplete'),
        ):
            host = new()
            host.installed = 'compatible'
            host.reloads, host.inspections = reloads, [refuses('invalid-request')] * 9
            self.assertEqual(host.repair(), code)
            self.assertEqual(host.pending.exists(), code == 'rollback-incomplete')
            if host.pending.exists():
                self.not_rolled_back(host, 'nginx-unavailable')
                self.assertEqual(host.restarted(), 'recovered')
            self.rolled_back(host, 'nginx-unavailable')
        # One that could say more before the repair has to say it afterwards.
        host = new()
        host.installed = 'compatible'
        host.reloads, host.inspections = [FAILED, WORKS], [None, refuses('invalid-request')]
        self.assertEqual(host.repair(), 'rollback-incomplete')


class RetainedTrust(Case):
    """The second visitor gets an error, and the repair had no reason to change the
    trust, or to restart a source installation."""

    def failing(self, host):
        self.repaired(host).answers[NAMES[1]] = ('204', '500')
        return host

    @both
    def test_everything_is_looked_at_without_another_restart(self, new):
        host = self.failing(new())
        self.assertEqual(host.repair(), 'proof-http-error')
        # A container is restarted once by every repair.
        once = [] if isinstance(host, Source) else ['restart']
        self.assertEqual(host.services, [*once, 'health', 'health'])
        self.rolled_back(host, 'proof-http-error')

    @both
    def test_a_service_that_stays_unwell(self, new):
        host = self.failing(new())
        host.leaves = 'service'
        for run in (host.repair, host.restarted, host.repair):
            self.assertEqual(run(), 'rollback-incomplete')
            self.not_rolled_back(host, 'health-check-failed')
        if isinstance(host, Source):
            self.assertEqual(host.restarts(), [])
        host.leaves = None
        self.assertEqual(host.restarted(), 'recovered')
        self.rolled_back(host, 'health-check-failed')

    @both
    def test_a_service_that_fails_only_during_the_undo(self, new):
        host = self.failing(new())
        host.after['rollback'] = lambda: setattr(host, 'leaves', 'service')
        self.assertEqual(host.repair(), 'rollback-incomplete')
        self.not_rolled_back(host, 'proof-http-error')
        self.assertIn('未撤销或无法确认： health-check-failed', host.said)

    @both
    def test_a_trust_that_changes_during_the_undo(self, new):
        host = self.failing(new())
        theirs = host.trust.read_text().replace(TOKEN, 'f' * 64)
        host.after['rollback'] = lambda: host.trust.write_text(theirs)
        self.assertEqual(host.repair(), 'rollback-incomplete')
        self.assertEqual(host.trust.read_text(), theirs, 'not overwritten')
        self.not_rolled_back(host, 'proof-http-error')
        if isinstance(host, Source):
            self.assertEqual(host.restarts(), [])


class Interrupted(Case):
    """The worker dies; its successor finds the journals as they were then."""

    @both
    def test_before_the_trust_was_written(self, new):
        host = new()
        before = host.state()
        host.killed(self)
        self.assertEqual(host.restarted(), 'recovered')
        self.assertEqual((host.state(), host.restarts()), (before, []))
        self.rolled_back(host, 'interrupted')

    @both
    def test_before_anything_was_changed(self, new):
        # Nginx cannot be asked, and need not be: nothing was pending.
        host = new()
        before = host.state()
        host.killed(self, 'check')
        host.inspections = [refuses('nginx-unavailable')] * 9
        self.assertEqual(host.restarted(), 'recovered')
        self.assertEqual((host.state(), host.restarts()), (before, []))
        self.rolled_back(host, 'interrupted')

    @on(Source)
    def test_after_the_commit_the_repair_is_kept(self, new):
        for host in (new(), self.repaired(new())):
            host.killed(self, 'commit')
            self.assertEqual(host.restarted(), 'completed')
            self.assertEqual((host.proved(), host.trusted()), (list(NAMES), True))
            self.assertFalse(host.journal().exists())

    @on(Docker)
    def test_a_journal_of_an_earlier_release(self, new):
        # It does not say what the repair was about to write, or whether it did.
        for written in (False, True):
            host = new()
            host.killed(self)
            record = json.loads(host.journal().read_text())
            self.assertIsNone(record.pop('updated'))
            host.journal().write_text(json.dumps(record))
            if written:
                host.trust.write_text('token ' + TOKEN)
            self.assertEqual(host.restarted(), 'recovered')
            self.assertFalse(host.trust.exists())
            self.assertEqual(host.restarts(), ['restart'] * written)

    @both
    def test_while_a_repair_runs_its_journal_is_left_alone(self, new):
        host = new()
        host.killed(self)
        host.busy = True
        self.assertEqual(host.restarted(), 'installer-busy')
        self.assertEqual((host.proved(), host.pending.exists()), (list(NAMES), True))
        self.assertEqual(self.last(host)[1]['result'], 'completed', 'of the earlier one')
        host.busy = False
        self.assertEqual(host.restarted(), 'recovered')


class TaskService(Case):
    """What the restarted service tells the console, and whose journal it takes."""

    def started(self, host, *claimed):
        """after_interruption() of the deployment's agent: (code, operation, notice)
        or None; claimed: files of a job its predecessor had begun."""
        folder = host.folder / 'queue'
        folder.mkdir(exist_ok=True)
        for name in claimed:
            (folder / name).write_text(json.dumps({'id': 'x', 'action': 'repair-ip'}))
            (folder / name).chmod(0o600)
        found, run = [], host.run
        host.run = lambda: found.append(host.service(folder))
        try:
            self.assertEqual(host.repair(), 'kept', 'it answers for every failure itself')
        finally:
            host.run = run
        self.assertEqual(list(folder.iterdir()) == [], found[0] is not None or not claimed)
        return found[0] and found[0][-3:]

    @both
    def test_an_undo_completed_later_keeps_the_first_reason(self, new):
        host = new()
        host.reloads = [FAILED, FAILED, FAILED, WORKS]
        self.assertEqual(host.repair(), 'rollback-incomplete')
        self.assertEqual(self.started(host), ('rollback-incomplete', 'repair-ip', None))
        self.assertEqual(self.started(host), ('nginx-unavailable', 'repair-ip', 'repair-recovered'))
        self.assertIsNone(self.started(host))

    @both
    def test_one_that_was_interrupted_has_none(self, new):
        host = new()
        host.killed(self)
        self.assertEqual(
            self.started(host, 'active.json', 'request.json'),
            ('interrupted', 'repair-ip', 'repair-recovered'),
        )

    @both
    def test_a_repair_in_the_terminal_keeps_its_journal(self, new):
        host = new()
        host.killed(self)
        host.busy = True
        self.assertIsNone(self.started(host), 'the last result stays what it was')
        # Its own job was interrupted as well: nobody has looked at that yet.
        self.assertEqual(
            self.started(host, 'active.json', 'request.json'),
            ('rollback-incomplete', 'repair-ip', None),
        )
        self.assertTrue(host.pending.exists() and host.journal().exists())


if __name__ == '__main__':
    unittest.main()
