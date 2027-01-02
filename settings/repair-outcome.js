// What a proxy repair did and what holds now, in words, for the administrator
// (repair-result.jsx shows it). Plain data in and out, so that a test can read
// what every answer of the host becomes.
import { jobErrorText } from './job-errors.js'
import { repairState } from './host-job.js'

export const phaseText = (phase, t) => ({
  checking: t('Checking the authorized route', '核对授权路由'),
  backup: t('Backing up the configuration', '备份配置'),
  install: t('Changing Nginx and restarting Electerm', '修改 Nginx 并重启 Electerm'),
  health: t('Checking the real visitor address over HTTPS', '经 HTTPS 验证真实访客 IP')
}[phase])

const when = (at, lang) => at ? new Date(at).toLocaleString(lang === 'zh' ? 'zh-CN' : 'en-GB', { dateStyle: 'medium', timeStyle: 'short' }) : ''

// No verification counts any more, or there never was one.
const without = ['restored', 'off', 'changed', 'unrecorded']

// Why a site that gave no usable answer could not be judged.
const silence = (why, t) => ({
  'proof-connect-failed': t('it cannot be reached over HTTPS on this host', '在宿主上无法通过 HTTPS 连接到它'),
  'proof-tls-failed': t('no TLS connection to it can be made', '无法与它建立 TLS 连接'),
  'proof-timeout': t('it does not answer in time', '它没有在规定时间内应答')
}[why] || (why ? t('Nginx answers with HTTP ', 'Nginx 返回 HTTP ') + why.slice(5) : t('it gave no answer over HTTPS on this host', '在宿主上经 HTTPS 访问时没有应答')))

// Both visitors of the check got the proof. More is not known: neither that a
// panel wrote the site again, nor that the proof is missing.
const notDistinct = 'proof-not-distinct'

// { type, title, now, lines }: title is the outcome with its date, a thing of
// the past; now says what holds at present; lines explain, domain by domain,
// and when all of them were last verified together.
export function repairOutcome(agent, t, lang) {
  const at = when(agent.finishedAt, lang)
  const dated = (en, cn) => t(en + (at ? ' (' + at + ')' : ''), cn + (at ? '（' + at + '）' : ''))
  const { then, now, domains, silent } = repairState(agent)
  const proof = agent.proof
  const full = proof?.full
  const count = (...states) => domains.filter(item => states.includes(item.state)).length
  const titles = {
    restored: dated('The last proxy repair is no longer in force', '上一次代理修复已不再生效'),
    completed: dated('Proxy repair completed', '代理修复完成'),
    partial: dated('Proxy repair completed for some domains only', '代理修复仅完成部分域名'),
    failed: dated('Proxy repair failed', '代理修复失败'),
    stuck: dated('Proxy repair failed, and undoing it was not completed', '代理修复失败，且未能完全撤销修改'),
    resolved: dated('An earlier proxy repair failed', '较早的一次代理修复曾失败')
  }
  const apart = t(': the real visitor address check did not pass; it could not be confirmed that two sources are told apart. Repair it.', '：真实访客 IP 验证未通过，未能确认两个来源可以被正确区分，需要修复。')
  const lines = []
  if (['failed', 'stuck'].includes(then)) {
    lines.push([
      phaseText(agent.phase, t) ? t('Failed at: ', '失败阶段：') + phaseText(agent.phase, t) : '',
      agent.failedDomain ? t('Domain: ', '域名：') + agent.failedDomain : '',
      jobErrorText(agent.errorCode, lang) || t('Check the host logs and the rollback status before retrying.', '请检查宿主日志和回滚状态后再试。')
    ].filter(Boolean).join(' · '))
    if (agent.notice === 'repair-recovered') lines.push(t('Recovered: the Nginx site and .env were restored automatically; you can repair again.', '已自动恢复：Nginx 站点与 .env 已还原，可重新修复。'))
  }
  if (then === 'resolved') lines.push(t('The sites were repaired and verified since: ', '此后站点已修复并验证：') + when(full?.at ?? proof.at, lang))
  if (without.includes(now)) {
    lines.push({
      restored: () => t('The real visitor address is not available until you repair again.', '重新修复前无法获得真实访客 IP。'),
      off: () => t('The real visitor address is not available: the service trusts no proxy. No restore of the original configuration is on record, so the settings were probably changed on the host.', '无法获得真实访客 IP：服务当前不信任任何代理。没有恢复原始配置的记录，可能是宿主上的设置被更改。'),
      changed: () => t('What was verified then does not count for the present settings. Run “Detect and Verify” in the management menu on the host; nothing was restored.', '当时的验证结果不适用于当前设置。请在宿主的管理菜单中运行“检测与验证”；原始代理配置并未恢复。'),
      unrecorded: () => t('The host reports neither a verification nor a restore, so nothing is claimed. Run “Detect and Verify” in the management menu on the host.', '宿主既没有报告验证结果，也没有报告已恢复原始配置，因此无法判断。请在宿主的管理菜单中运行“检测与验证”。')
    }[now]())
  } else {
    lines.push(...domains.map(({ domain, state, why, code }) => domain + {
      holds: () => t(': verified over HTTPS on this host', '：已在宿主上经 HTTPS 验证'),
      unknown: () => silent
        ? t(': cannot be confirmed now, because nobody looked', '：当前无法确认，因为没有进行检查')
        : t(': cannot be confirmed now, ', '：当前无法确认，') + silence(why, t),
      lost: () => why === notDistinct
        ? apart
        : t(': verified before; it answers, but no longer with a valid private proof. A site written again since the repair, for example by a panel, is a common cause. Repair again.', '：此前已验证，现在能够应答，但不再有有效的私有证明。修复后站点配置被重新生成（例如由面板）是常见原因，请重新修复。'),
      gone: () => t(': verified before, but no site of Nginx leads to this deployment under this name any more. If that was intended, run “Detect and Verify” on the host.', '：此前已验证，但 Nginx 中已没有以此域名指向本部署的站点。如属有意移除，请在宿主运行“检测与验证”。'),
      unchecked: () => t(': its site was found in Nginx and not checked yet. Run “Detect and Verify” on the host.', '：在 Nginx 中发现了它的站点，但尚未检查。请在宿主运行“检测与验证”。'),
      left: () => code === notDistinct
        ? apart
        : code === 'proxy-proof-failed'
          ? t(': the site answers without a valid private proof. Repair it.', '：站点能够应答，但没有有效的私有证明，需要修复。')
          : t(': not repaired, left as it was. ', '：未修复，保持原样。') + jobErrorText(code, lang)
    }[state]()))
    if (now && (count('unknown') || (now === 'unconfirmed' && !domains.length))) {
      lines.push(silent || !count('unknown')
        ? t('This alone is no reason to repair again: the task service on the host does not run or reports nothing, so the sites are not looked at. Run “electerm-captcha status” on the host to see what holds now.', '这本身不代表需要重新修复：宿主任务服务没有运行或没有报告，因此未检查站点。请在宿主上运行“electerm-captcha status”查看当前状态。')
        : t('A missing answer alone is no reason to repair again: check that Nginx runs and that the site opens. The host looks again every minute.', '没有应答本身不代表需要重新修复：请确认 Nginx 正在运行且站点可以打开。宿主每分钟会重新检查。'))
    }
    if (now && now !== 'verified' && full === null) lines.push(t('All of these domains were never verified together.', '这些域名尚未全部通过过完整验证。'))
  }
  if (full && now !== 'restored') {
    const names = domains.map(item => item.domain).sort().join()
    const same = without.includes(now) ? false : full.domains.slice().sort().join() === names
    lines.push(t('Last complete verification: ', '上次完整验证：') + when(full.at, lang) + (same || !full.domains.length ? '' : t(', then only for ', '，当时只包括 ') + full.domains.join(t(', ', '、'))))
  }
  const parts = [
    [count('holds'), t(' verified', ' 个已验证')],
    [count('unknown'), t(' not confirmed', ' 个无法确认')],
    [count('lost'), t(' no longer in force', ' 个已失效')],
    [count('left'), t(' not repaired', ' 个未修复')],
    [count('unchecked'), t(' not checked yet', ' 个尚未检查')],
    [count('gone'), t(' without a site', ' 个已没有站点')]
  ].filter(([n]) => n).map(([n, words]) => n + words)
  const checked = proof?.checked ? t(' (checked ', '（检查时间：') + when(proof.checked, lang) + t(')', '）') : ''
  const present = {
    restored: t('the original proxy configuration has been restored', '已恢复原始代理配置') + (proof?.at ? t(' (', '（') + when(proof.at, lang) + t(')', '）') : ''),
    off: t('no proxy is trusted', '未信任任何代理'),
    changed: t('the proxy trust was changed since and is not verified', '代理信任在此后已更改，尚未验证'),
    unrecorded: t('cannot be determined', '无法判断'),
    // Where the host cannot read Nginx, only the domains it knows are meant.
    verified: proof?.listed ? t('verified on every domain', '全部域名已验证') : t('verified on every domain that was checked', '已检查的域名全部已验证')
  }[now] || (parts.length ? parts.join(t(', ', '，')) : t('not confirmed', '无法确认'))
  return {
    type: ['failed', 'stuck'].includes(then) ? 'error' : ['restored', 'off'].includes(now) ? 'info' : now === 'verified' ? (then === 'resolved' ? 'info' : 'success') : 'warning',
    title: titles[now === 'restored' ? now : then],
    now: now && { state: now, text: t('Now: ', '当前：') + present + (without.includes(now) ? '' : checked) },
    lines
  }
}
