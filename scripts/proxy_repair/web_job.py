"""The web repair job, its journal, recovery after an interruption, and revocation."""

import contextlib
import json
import os
import pwd
import re
import shutil
import stat
import tempfile
from pathlib import Path

import job_errors
import provision_updater
import proxy_config
from manager import common, deploy, host_env, messages, systemd

from . import env_file, nginx_route, repair_plan, root_helper, sudo_rule, undo, verification

JOURNAL = 'proxy-repair-journal.json'
LOCK = '.captcha-plus-install.lock'


ENV_BACKUP_PREFIX = '.captcha-plus-proxy-backup-'


def prune_env_backups(host, keep):
    """After a verified repair, keep the newest `keep` private .env copies."""
    backups = []
    for entry in host.iterdir():
        if (
            entry.name.startswith(ENV_BACKUP_PREFIX)
            and not entry.is_symlink()
            and entry.is_dir()
            and entry.stat().st_uid == os.getuid()
        ):
            backups.append((entry.stat().st_mtime_ns, entry))
    for _, entry in sorted(backups, reverse=True)[max(1, keep) :]:
        # The repair is kept by now; a leftover copy does not make it fail.
        shutil.rmtree(entry, ignore_errors=True)


def repair_job(settings, destination, command, progress, admin=False):
    """The fixed repair: back up .env, apply through the helper, restart, prove, commit.

    The worker runs it with the deployment user's passwordless rule;
    terminal repair-ip runs it with the administrator's own sudo (admin).
    """

    def helper_op(action):
        return root_helper.helper_call(helper, action, admin=admin)

    if command[:2] != ['source', 'upgrade']:
        raise job_errors.JobError('repair-not-authorized')
    host = Path(command[command.index('--host') + 1]).resolve()
    unit = command[command.index('--systemd') + 1]
    helper = root_helper.helper_for(host, unit)
    if root_helper.helper_state(helper) not in root_helper.USABLE:
        raise job_errors.JobError('helper-upgrade-required')
    with job_errors.failing_as('repair-plan-invalid'):
        plan = repair_plan.read_plan(settings)
    names = repair_plan.domains(plan)
    with contextlib.ExitStack() as stack:
        with job_errors.failing_as('installer-busy'):
            stack.enter_context(common.operation_lock(host / LOCK))
        if (settings / JOURNAL).exists():
            # An earlier repair left its undo incomplete, or was interrupted.
            undo.recovered(
                settings,
                lambda: undo_interrupted(settings, host, unit, helper, admin, later_edits=True),
            )
        with job_errors.failing_as('host-config-changed'):
            path, original, env, port = repair_plan.live_env(host, unit)
            for name in names:
                repair_plan.verify_domain(name, env)
            common.require(port == plan['port'], 'Listener changed since authorization')
            expected = dict(zip(proxy_config.KEYS, ('trusted-proxy', '127.0.0.1', plan['token'])))
            trusted = all(env.get(k) == v for k, v in expected.items())
            common.require(
                (
                    env.get(proxy_config.KEYS[0], 'disabled') in ('', 'disabled')
                    and not env.get(proxy_config.KEYS[2])
                )
                or trusted,
                'Existing trust differs from authorized plan',
            )
        with job_errors.failing_as('env-update-failed'):
            # Right as it is: .env is not written, and nothing is restarted.
            new = original if trusted else env_file.edit_env(original, expected, env_file.parse_env)
        progress('backup')
        with job_errors.failing_as('env-update-failed'):
            backup = Path(tempfile.mkdtemp(prefix=ENV_BACKUP_PREFIX, dir=host))
            env_file.atomic_env(backup / 'env', original)
            # Lets a restarted worker undo exactly this job (recover_repair).
            env_file.atomic_env(
                settings / JOURNAL,
                json.dumps(
                    {
                        'backup': backup.name,
                        'original': root_helper.sha256(original),
                        'updated': root_helper.sha256(new),
                    }
                ),
            )
        control = systemd.SystemdControl(unit)
        sites = None
        # tried: the helper was asked to change Nginx, whatever came of it.
        tried = applied = changed = False
        try:
            progress('install')
            with job_errors.failing_as('helper-check-failed'):
                helper_op('check')
                found = root_helper.nothing_pending(helper, admin)
                sites = nginx_route.survey_domains(names, helper, admin, found)
            with job_errors.failing_as('helper-apply-failed'):
                tried = True
                helper_op('apply')
            applied = True
            if path.read_text() != original:
                raise job_errors.JobError('host-config-changed')
            if not trusted:
                with job_errors.failing_as('env-update-failed'):
                    env_file.atomic_env(path, new)
                    changed = True
                with job_errors.failing_as('service-restart-failed'):
                    control.command('stop')
                    control.command('start')
            progress('health')
            with job_errors.failing_as('health-check-failed'):
                systemd.check_source_http(unit, ('127.0.0.1', port, ''))
            # Each domain of the deployment is proved on its own.
            with job_errors.failing_as('proxy-proof-failed'):
                result = nginx_route.verify_domains(sites)
            with job_errors.failing_as('helper-apply-failed'):
                helper_op('commit')
        except BaseException as exc:
            back = None
            # What another repair left pending is not touched, and not judged.
            if tried and undo.reason(exc) != 'repair-pending':
                back = undo.Undo(undo.known(sites))
                if changed:
                    back.step(lambda: put_back(control, path, new, original))
                # When apply failed, the helper has undone it, or failed at that
                # too: it is asked below, and not made to try once more.
                if applied:
                    back.step(lambda: helper_op('rollback'))
                back.step(lambda: undo.require_sites(helper, back.before, admin))
                back.step(lambda: require_trust(path, original))
                back.step(lambda: systemd.check_source_http(unit, ('127.0.0.1', port, '')))
            undo.conclude(
                settings, 'terminal' if admin else 'console', settings / JOURNAL, exc, back
            )
            raise
        (settings / JOURNAL).unlink(missing_ok=True)
        verification.save(settings, expected, result, 'terminal' if admin else 'console')
        prune_env_backups(host, deploy.keep_backups())
        return result


def read_journal(settings):
    path = settings / JOURNAL
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        common.require(
            stat.S_ISREG(s.st_mode)
            and s.st_uid == os.getuid()
            and not s.st_mode & 0o077
            and s.st_size <= 4096,
            'Invalid repair journal',
        )
        record = json.loads(f.read(4097))
    common.require(
        set(record) == {'backup', 'original', 'updated'}
        and re.fullmatch(re.escape(ENV_BACKUP_PREFIX) + r'[A-Za-z0-9_]+', record['backup'])
        and all(re.fullmatch(r'[a-f0-9]{64}', record[k]) for k in ('original', 'updated')),
        'Invalid repair journal',
    )
    return record


def put_back(control, path, written, original):
    """.env as it was, and the service with it; when somebody changed .env since,
    it is theirs and stays. Stopped first: if that fails, .env still says that a
    restart is due, and the next run can complete this."""
    if path.read_text() == written:
        control.command('stop')
        try:
            env_file.atomic_env(path, original)
        finally:
            control.command('start')
    else:
        # Our own restart may have been what failed.
        control.command('start')


def require_trust(path, original):
    """What the repair may have changed in .env; other lines are not its own."""

    def trust(text):
        env = env_file.parse_env(text)
        return [env.get(key) or '' for key in proxy_config.KEYS]

    text = path.read_text()
    undo.require(
        text == original or trust(text) == trust(original),
        'The proxy trust differs from that of before the repair',
    )


def recover_repair(settings, command):
    """Undo a repair-ip job the worker was running when it died, or whose undo it
    could not complete.

    Called by a restarted worker before it accepts new jobs. Returns
    'completed' when the job had already committed, otherwise 'recovered'.
    JobError installer-busy: another run holds the deployment; nothing was
    touched, and the journal may be that run's own.
    """
    if command[:2] != ['source', 'upgrade']:
        raise job_errors.JobError('repair-not-authorized')
    host = Path(command[command.index('--host') + 1]).resolve()
    unit = command[command.index('--systemd') + 1]
    helper = root_helper.helper_for(host, unit)

    def locked():
        with contextlib.ExitStack() as stack:
            with job_errors.failing_as('installer-busy'):
                stack.enter_context(common.operation_lock(host / LOCK))
            return undo_interrupted(settings, host, unit, helper)

    return undo.recovered(settings, locked)


def undo_interrupted(settings, host, unit, helper, admin=False, later_edits=False):
    """What recover_repair does, for a caller that holds the operation lock.

    The helper restores the sites only while its own journal is pending, and
    only if they still match the digests it recorded; .env is restored only if
    it still holds exactly what that job wrote. A .env changed since then needs
    a person, or stays as it is for a repair that starts from it (later_edits).
    """
    with job_errors.failing_as('repair-plan-invalid'):
        record = read_journal(settings)
    if root_helper.helper_state(helper) not in root_helper.USABLE:
        raise job_errors.JobError('helper-upgrade-required')
    with job_errors.failing_as('helper-check-failed'):
        pending = root_helper.helper_status(helper, admin)['pending']
    with job_errors.failing_as('rollback-incomplete'):
        if pending:
            root_helper.fixed_sudo(helper, 'rollback', admin)
        control = systemd.SystemdControl(unit)
        before = verification.sites_before(settings)

        def require_sites():
            # Nothing pending and nothing known of before: there is nothing to see.
            return not (pending or before) or undo.require_sites(helper, before, admin, later_edits)

        if not record:
            # It ended before it changed .env, or anything.
            require_sites()
            control.command('start')
            return 'recovered'
        path = host / '.env'
        text = path.read_text()
        current = root_helper.sha256(text)
        if current == record['updated'] and not pending and committed(settings, helper, admin):
            (settings / JOURNAL).unlink()
            with job_errors.failing_as('service-restart-failed'):
                control.command('start')
            return 'completed'
        if current == record['updated'] != record['original']:
            saved = (host / record['backup'] / 'env').read_text()
            common.require(root_helper.sha256(saved) == record['original'], 'Repair backup changed')
            put_back(control, path, text, saved)
        else:
            control.command('start')
        # Another .env by now was written by somebody else.
        same = root_helper.sha256(path.read_text()) == record['original']
        undo.require(same or later_edits, '.env changed outside the repair')
        same = require_sites() and same
        port = repair_plan.read_plan(settings)['port']
        systemd.check_source_http(unit, ('127.0.0.1', port, ''))
        (settings / JOURNAL).unlink()
    return 'recovered' if same else 'settled'


def committed(settings, helper, admin):
    """Whether the job of the journal had come to its good end. Nothing pending and
    the new .env are not enough: an undo that only the .env resisted looks the same."""
    if verification.unfinished_repair(verification.load(settings)):
        return False
    sites = root_helper.helper_finds(helper, admin)['sites'] or ()
    return all(site.get('refused') or site.get('proof') == 'active' for site in sites)


def revoke_console(args):
    """Only the console's permission: its sudo rule. The repaired Nginx
    sites, the helper, the private proof and the proxy trust stay as they are.
    True when there was a rule."""
    host = host_env.detect_host(args.host)
    helper = root_helper.helper_for(host, args.systemd)
    user = pwd.getpwuid(os.getuid()).pw_name
    if not sudo_rule.existing_rule(helper, user):
        return False
    common.run('sudo', 'rm', '--', root_helper.policy_for(helper))
    return True


def revoke(args):
    """Remove the web repair completely: sudo rule, helper, site change and plan.

    Used by uninstall and by `source revoke-repair`. The sudo rule goes
    first, so nothing new can start; the helper then undoes the Nginx change
    with the administrator's own sudo (refusing a site edited since the
    repair) and deletes itself. .env loses the proxy keys only if they still
    hold the authorized values. Returns True if .env changed.
    """
    if not args.systemd:
        return False
    host = host_env.detect_host(args.host)
    unit = args.systemd
    helper = root_helper.helper_for(host, unit)
    if revoke_console(args):
        messages.say('Web proxy repair: passwordless helper rule removed')
    if helper.parent.exists() or helper.parent.is_symlink():
        common.require(not helper.parent.is_symlink(), 'Invalid helper directory')
        proxy_config.root_owned(helper.parent)
        state = root_helper.helper_state(helper)
        common.require(
            state != 'unknown',
            'Installed repair helper matches no release; it was left for administrator review',
        )
        # Protocol 1 helpers cannot revoke; the known files are replaced first.
        if state == 'upgradable':
            root_helper.install_helper_files(helper)
        root_helper.helper_call(helper, 'revoke', admin=True)
        messages.say('Web proxy repair: Nginx site restored; helper, plan and backups removed')
    envfile = host / '.env'
    settings = provision_updater.settings_path(env_file.parse_env(envfile.read_text()), host)
    planfile = settings / 'proxy-repair.json'
    changed = False
    if planfile.exists() or planfile.is_symlink():
        plan = repair_plan.read_plan(settings)
        text = envfile.read_text()
        env = env_file.parse_env(text)
        if all(
            env.get(k) == v
            for k, v in zip(proxy_config.KEYS, ('trusted-proxy', '127.0.0.1', plan['token']))
        ):
            env_file.atomic_env(
                envfile, env_file.remove_env(text, proxy_config.KEYS, env_file.parse_env)
            )
            changed = True
            messages.say('Web proxy repair: proxy trust removed from .env')
        planfile.unlink()
        (settings / JOURNAL).unlink(missing_ok=True)
        verification.restored(settings)
    return changed
