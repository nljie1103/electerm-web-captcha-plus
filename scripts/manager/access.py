"""The host permissions of one installer run: online update and the console's
Nginx repair, planned with everything else and granted after the extension
itself is in place.

They are independent. Asking for one never grants the other, and a run that
asks for neither (a normal upgrade) keeps both exactly as they are: it only
loads the new release into a host service that is already there and replaces
an outdated repair helper, whose fixed operations stay the same.

  source      one task service running as the deployment user
              (provision_updater), restart permission through sudo, and for
              the repair a root helper with its own sudo rule
  docker      as root: the root host agent and its capabilities.json, the
              repair as a single-use grant that expires; otherwise the
              user-level update service, without Nginx repair
"""

import os
import pwd
import subprocess
import sys

from . import common, consent, docker_host, lang, messages, preflight, report

FAILURES = (common.InstallError, OSError, subprocess.SubprocessError, ValueError)
UPDATE = '在线更新授权 / Online update permission'
REPAIR = '网页一键修复授权（Nginx） / Console Nginx repair permission'
HELPER = 'Nginx 修复器 / Nginx repair helper'
SERVICE = '宿主任务服务 / Host task service'


def wanted_repair(args):
    return bool(getattr(args, 'web_repair', False)) and not getattr(args, 'no_web_repair', False)


# A permission is not a repair: said in the menu, the plan and the result.
GRANTED = (
    '网页修复已授权，本次未修改 Nginx 配置 / '
    'Repair in the web console is authorized; the Nginx configuration was not changed'
)


def granted(domains, until, seen=True):
    """The result of authorizing the console, and of nothing else. until: how
    long the permission lasts, already in the language of this run. seen:
    whether the service that would repair reports the permission by now."""
    report.record('done', GRANTED, ', '.join(str(d) for d in domains) + ' · ' + until)
    if not seen:
        report.finish(
            lang.t(
                '宿主任务服务尚未确认这项授权，网页中暂时不能使用修复。请稍后在菜单中查看“网页修复授权”；'
                '如仍未授权，请查看服务日志。',
                'The host task service has not confirmed this permission yet, so the console cannot use it for now. '
                'Look at "Web Repair Authorization" in the menu a little later; if it is still unauthorized, '
                'look at the log of the service.',
            )
        )


def single_use(grant):
    import docker_cli

    return lang.t('仅一次，有效至 ', 'single use, valid until ') + docker_cli.grant_text(grant)


def until_revoked():
    return lang.t('直到撤销前有效', 'valid until it is revoked')


def unavailable(plan, name, reason):
    plan.note('unavailable', lang.pick(name) + ': ' + messages.text(reason))


# An installed repair helper ---------------------------------------------------


def plan_helper(plan, helper):
    """An upgrade also replaces the files of an earlier release's helper: the
    same fixed operations on the same sites, no new permission. Returns the
    facts to approve, or None when there is nothing to replace."""
    from proxy_repair import root_helper

    condition = root_helper.helper_condition(helper)
    if not (helper.parent.exists() or helper.parent.is_symlink()):
        return None
    if condition in ('current', 'missing', 'modified'):
        texts = {
            'current': ('preserve', '已是本版本 / already from this release'),
            'missing': ('caution', '文件缺失，保持原样；可在菜单中重新授权 / files are missing, left as they are; authorize again to repair it'),
            'modified': ('caution', '与任何发布版本都不一致，保持原样，请人工检查 / matches no release and is left as it is; review it'),
        }  # fmt: skip
        section, text = texts[condition]
        plan.note(section, lang.pick(HELPER) + ': ' + lang.pick(text))
        return None
    facts = {'helper': str(helper), 'condition': condition}
    plan.need(
        'helper-upgrade',
        facts,
        'upgrade',
        f'{lang.pick(HELPER)}: '
        + lang.t(
            '替换为本版本的文件；仍只能对已授权站点执行固定操作，授权现状不变',
            "replaced with this release's files; still only the fixed operations on the authorized sites, permissions unchanged",
        ),
    )
    return facts


def upgrade_helper(facts, user=None):
    """user: the deployment user whose existing sudo rule names the operations."""
    from pathlib import Path

    from proxy_repair import root_helper, sudo_rule

    consent.approved('helper-upgrade', facts, lambda plan: None)
    helper = Path(facts['helper'])
    root_helper.install_helper_files(helper)
    if user and sudo_rule.existing_rule(helper, user):
        # The rule of a release before v0.14.1 lacks the read-only operations.
        sudo_rule.install_rule(helper, user)
    print(lang.t('Nginx 修复器已更新', 'Web proxy repair: helper upgraded'))
    report.record('done', HELPER, '已更新到本版本 / updated to this release')


# Source ----------------------------------------------------------------------


class SourceAccess:
    def __init__(self, args, host):
        self.args, self.host, self.unit = args, host, args.systemd
        self.updater = self.repair = self.helper_facts = self.granted = None
        self.worker = self.now = None
        self.repair_reason = None

    def plan(self, plan):
        import provision_updater
        from proxy_repair import root_helper, terminal_setup

        args = self.args
        asked = bool(args.online_update or wanted_repair(args))
        if not self.unit:
            for name, on in ((UPDATE, args.online_update), (REPAIR, wanted_repair(args))):
                if on:
                    unavailable(
                        plan, name, '需要 systemd 服务 / needs the systemd service of the host'
                    )
            self.repair_reason = '需要 systemd 服务 / needs the systemd service of the host'
            return
        self.worker = provision_updater.source_worker(self.host, self.unit)
        now = {'update': False, 'repair': False}
        if asked and self.worker:
            now = provision_updater.authorized(self.host, self.unit)
        self.now = now
        if wanted_repair(args):
            settings = self.settings()
            try:
                self.repair = terminal_setup.assess(args, settings, args.domain)
                if self.repair['kind'] in ('kept', 'unavailable'):
                    self.repair_reason = self.repair['reason']
            except FAILURES as exc:
                if args.domain:
                    raise
                self.repair = None
                self.repair_reason = str(exc)
        repair = bool(self.repair) and not self.repair_reason
        if args.online_update or repair:
            self.updater = provision_updater.assess(
                args,
                plan,
                update=bool(args.online_update or now['update']),
                repair=bool(repair or now['repair']),
            )
            if self.updater is None and repair:
                self.repair_reason = getattr(args, 'worker_unavailable', None) or str(
                    lang.pick(SERVICE)
                )
                repair = False
        if repair:
            terminal_setup.describe(self.repair, plan)
        elif wanted_repair(args):
            if self.repair:
                terminal_setup.describe(self.repair, plan)
            else:
                unavailable(plan, REPAIR, self.repair_reason)
        else:
            self.helper_facts = plan_helper(plan, root_helper.helper_for(self.host, self.unit))
        if not asked and self.worker and self.worker['enabled']:
            plan.note(
                'preserve',
                lang.pick(SERVICE)
                + ' '
                + self.worker['name']
                + lang.t('：权限不变，升级后载入新版本', ': same permissions, loads the new release afterwards'),
            )  # fmt: skip

    def settings(self):
        """The private settings directory, or None before the first start."""
        import provision_updater

        try:
            directory = provision_updater.service_facts(self.args, settings_required=False)[5]
        except FAILURES:
            # The assessment itself says what is wrong with the service.
            return None
        return directory if directory.is_dir() else None

    def before(self):
        """The restart rule goes in before the extension's own restart, which
        then runs with fresh, passwordless sudo and so proves the rule: one
        restart instead of a separate one."""
        import provision_updater

        updater = self.updater
        if updater and updater['state'] == 'missing' and consent.planned('updater-grant'):
            consent.approved(
                'updater-grant',
                {'unit': updater['ctl'].unit, 'user': updater['user']},
                lambda plan: None,
            )
            if (
                updater.get('unseen')
                and provision_updater.grant_state(updater['ctl'], updater['user']) != 'missing'
            ):
                return
            provision_updater.install_rule(updater['ctl'], updater['user'])
            self.granted = (updater['user'], updater['ctl'].unit)

    def undo(self):
        """The extension failed: nothing this run granted stays."""
        import provision_updater

        if self.granted:
            provision_updater.remove_rule(*self.granted)
            report.record(
                'skipped',
                'sudo stop/start 授权 / stop/start permission',
                '安装失败，已移除 / removed again because the installation failed',
            )
            self.granted = None

    def apply(self):
        import provision_updater
        from proxy_repair import terminal_setup

        args = self.args
        repair = bool(self.repair) and not self.repair_reason
        if self.helper_facts:
            try:
                upgrade_helper(self.helper_facts, pwd.getpwuid(os.getuid()).pw_name)
            except FAILURES as exc:
                report.record('failed', HELPER, str(exc))
        if not self.updater:
            self.keep()
        else:
            now = self.now
            update = bool(args.online_update or now['update'])
            try:
                settings = provision_updater.provision(
                    args, update=update, repair=bool(repair or now['repair'])
                )
            except FAILURES as exc:
                self.undo()
                for name, on in ((UPDATE, args.online_update), (REPAIR, wanted_repair(args))):
                    if on:
                        report.record('failed', name, str(exc))
                return
            if args.online_update:
                report.record(
                    'done',
                    UPDATE,
                    '已授权：仅可更新 CAPTCHA Plus / granted: updates of CAPTCHA Plus only',
                )
            if repair:
                try:
                    # The same request as the plan: --domain or every site.
                    ok = terminal_setup.configure(args, settings, args.domain)
                    reason = '' if ok else '未授权 / not authorized'
                except consent.PlanChanged:
                    self.withdraw(update, now['repair'])
                    raise
                except FAILURES as exc:
                    ok, reason = False, str(exc)
                if ok:
                    granted(
                        self.repair.get('domains') or [self.repair.get('domain') or ''],
                        until_revoked(),
                        provision_updater.repair_seen(settings),
                    )
                else:
                    self.withdraw(update, now['repair'])
                    report.record('failed', REPAIR, reason)
        if wanted_repair(args) and self.repair_reason:
            report.record('failed', REPAIR, str(self.repair_reason))
        if args.online_update and not self.updater:
            report.record(
                'failed',
                UPDATE,
                getattr(args, 'worker_unavailable', None)
                or '需要 systemd 服务 / needs the systemd service of the host',
            )

    def withdraw(self, update, repair):
        """The repair was not granted after all: the service keeps only the rest."""
        import provision_updater

        try:
            provision_updater.set_capabilities(self.args, update, repair)
        except FAILURES as exc:
            report.record('failed', SERVICE, str(exc))

    def keep(self):
        """A normal upgrade: the same permissions with the new release's code."""
        import provision_updater

        if not self.worker or not self.worker['enabled']:
            return
        target = preflight.target_version(self.args)
        try:
            state = provision_updater.adapt_worker(self.args, target)
            report.record(
                'skipped' if state == 'suspended' else 'kept',
                SERVICE,
                {
                    'suspended': f'{target} 不支持相互独立的授权，服务已停用，需要时请重新授权 / '
                    f'{target} does not know separate permissions; the service was switched off, authorize it again when needed',
                    'deferred': '有任务正在执行，稍后载入新版本 / a job is running; it loads the new release later',
                }.get(state, '权限不变，已载入新版本 / same permissions, new release loaded'),
            )
        except FAILURES as exc:
            report.record('failed', SERVICE, str(exc))


# Docker ----------------------------------------------------------------------


class DockerAccess:
    """A Docker deployment administered as root: the root host agent."""

    def __init__(self, args, dep):
        self.args, self.dep = args, dep
        self.found = self.helper_facts = self.repair_reason = None

    def plan(self, plan):
        import docker_cli
        from proxy_repair import docker_job

        args, dep = self.args, self.dep
        docker_cli.require_agent_release(dep, preflight.target_version(args))
        docker_cli.plan_update(plan, dep, args.online_update)
        if not wanted_repair(args):
            self.helper_facts = plan_helper(plan, docker_job.helper_for(dep.compose, dep.service))
            return
        try:
            self.found = docker_job.assess(dep, args.domain, registered=False)
        except FAILURES as exc:
            if args.domain:
                raise
            self.repair_reason = str(exc)
            unavailable(plan, REPAIR, exc)
            return
        docker_cli.describe_grant(plan, self.found, docker_cli.grant_hours(args), bound=False)

    def before(self):
        pass

    def undo(self):
        pass

    def apply(self):
        import docker_cli
        from proxy_repair import docker_job

        args, dep = self.args, self.dep
        guard = '持久化保护（宿主代理） / persistence guard (host agent)'
        if self.helper_facts:
            try:
                upgrade_helper(self.helper_facts)
            except FAILURES as exc:
                report.record('failed', HELPER, str(exc))
        try:
            docker_cli.refresh_agent(dep)
            report.record('done', guard)
        except FAILURES as exc:
            messages.say('Host agent: ' + str(exc), file=sys.stderr)
            print(
                lang.t(
                    'CAPTCHA Plus 已安装并写入 Compose 文件；但面板改写后负责恢复它的保护没有运行。请再次运行安装或升级以启动它。',
                    'CAPTCHA Plus is installed and registered in the Compose file; the guard that restores '
                    'it after a panel rewrite is not running. Rerun the installer to start it.',
                ),
                file=sys.stderr,
            )
            report.record('failed', guard, str(exc))
            for name, on in ((UPDATE, args.online_update), (REPAIR, wanted_repair(args))):
                if on:
                    report.record('failed', name, '宿主代理未运行 / the host agent is not running')
            return
        if args.online_update:
            try:
                docker_cli.enable_update(args, dep)
                report.record(
                    'done',
                    UPDATE,
                    '已授权：仅可更新 CAPTCHA Plus / granted: updates of CAPTCHA Plus only',
                )
            except FAILURES as exc:
                report.record('failed', UPDATE, str(exc))
        if not wanted_repair(args):
            return
        if self.repair_reason:
            report.record('failed', REPAIR, self.repair_reason)
            return
        try:
            # The deployment as it runs now, compared with the accepted plan.
            found = docker_job.assess(dep, args.domain)
            consent.approved(
                'docker-repair-grant', docker_cli.grant_facts(found, bound=False), lambda p: None
            )
            grant = docker_cli.grant(dep, found, docker_cli.grant_hours(args))
            granted(found['domains'], single_use(grant))
        except FAILURES as exc:
            report.record('failed', REPAIR, str(exc))


class UserDockerAccess:
    """A Docker deployment of an ordinary user: the user-level update service."""

    def __init__(self, args, fresh=False):
        self.args, self.updater, self.fresh = args, None, fresh

    def plan(self, plan):
        import provision_updater

        if self.args.online_update and self.fresh:
            # Its container and settings exist only afterwards; provision() checks them.
            self.updater = {'state': None}
            provision_updater.describe_worker(
                plan, '', pwd.getpwuid(os.getuid()).pw_name, False, True, False
            )
        elif self.args.online_update:
            self.updater = provision_updater.assess(self.args, plan)
        if wanted_repair(self.args):
            unavailable(plan, REPAIR, NEEDS_ROOT)

    def before(self):
        pass

    def undo(self):
        pass

    def apply(self):
        import provision_updater

        if self.args.online_update:
            if not self.updater:
                report.record('failed', UPDATE, getattr(self.args, 'worker_unavailable', '') or '')
            else:
                try:
                    provision_updater.provision(self.args)
                    report.record(
                        'done',
                        UPDATE,
                        '已授权：仅可更新 CAPTCHA Plus / granted: updates of CAPTCHA Plus only',
                    )
                except FAILURES as exc:
                    report.record('failed', UPDATE, str(exc))
        if wanted_repair(self.args):
            report.record('failed', REPAIR, NEEDS_ROOT)


NEEDS_ROOT = (
    'Docker 部署的 Nginx 修复需要以 root 运行安装器 / '
    'for a Docker deployment the Nginx repair needs the installer to run as root'
)


def of(args, host=None):
    """The permissions model of this run's deployment."""
    if args.mode == 'source':
        return SourceAccess(args, host)
    if os.geteuid() == 0:
        dep, _ = docker_host.deployment(args)
        return DockerAccess(args, dep)
    return UserDockerAccess(args)
