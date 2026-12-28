// What a proxy repair did, in words: while it runs, after it ended, and
// later, when it is a thing of the past. Shown at the top of the console
// until it is closed (RepairNotice) and in Access protection.
import React from 'react'
import { Alert, Button, Tag } from 'antd'
import { jobErrorText } from './job-errors.js'
import { repairState, repairing } from './host-job.js'

export const phaseText = (phase, t) => ({
  checking: t('Checking the authorized route', '核对授权路由'),
  backup: t('Backing up the configuration', '备份配置'),
  install: t('Changing Nginx and restarting Electerm', '修改 Nginx 并重启 Electerm'),
  health: t('Checking the real visitor address over HTTPS', '经 HTTPS 验证真实访客 IP')
}[phase])

const when = (at, lang) => at ? new Date(at).toLocaleString(lang === 'zh' ? 'zh-CN' : 'en-GB', { dateStyle: 'medium', timeStyle: 'short' }) : ''

const colors = { verified: 'green', unconfirmed: 'orange', lost: 'red', undone: 'default' }

// { type, title, now, lines }: title is the outcome with its date, a thing of
// the past; now says what holds at present; lines explain, domain by domain.
export function repairOutcome(agent, t, lang) {
  const at = when(agent.finishedAt, lang)
  const dated = (en, cn) => t(en + (at ? ' (' + at + ')' : ''), cn + (at ? '（' + at + '）' : ''))
  const { then, now, domains, silent } = repairState(agent)
  const count = state => domains.filter(item => item.state === state).length
  const titles = {
    undone: dated('The last proxy repair is no longer in force', '上一次代理修复已不再生效'),
    completed: dated('Proxy repair completed', '代理修复完成'),
    partial: dated('Proxy repair completed for some domains only', '代理修复仅完成部分域名'),
    failed: dated('Proxy repair failed', '代理修复失败'),
    stuck: dated('Proxy repair failed, and undoing it was not completed', '代理修复失败，且未能完全撤销修改'),
    resolved: dated('An earlier proxy repair failed', '较早的一次代理修复曾失败')
  }
  const lines = []
  if (['failed', 'stuck'].includes(then)) {
    lines.push([
      phaseText(agent.phase, t) ? t('Failed at: ', '失败阶段：') + phaseText(agent.phase, t) : '',
      agent.failedDomain ? t('Domain: ', '域名：') + agent.failedDomain : '',
      jobErrorText(agent.errorCode, lang) || t('Check the host logs and the rollback status before retrying.', '请检查宿主日志和回滚状态后再试。')
    ].filter(Boolean).join(' · '))
    if (agent.notice === 'repair-recovered') lines.push(t('Recovered: the Nginx site and .env were restored automatically; you can repair again.', '已自动恢复：Nginx 站点与 .env 已还原，可重新修复。'))
  }
  if (then === 'resolved') lines.push(t('The sites were repaired and verified since: ', '此后站点已修复并验证：') + when(agent.proof.at, lang))
  if (now === 'undone') lines.push(t('The real visitor address is not available until you repair again.', '重新修复前无法获得真实访客 IP。'))
  else {
    lines.push(...domains.map(({ domain, state, code }) => domain + {
      holds: () => t(': verified over HTTPS on this host', '：已在宿主上经 HTTPS 验证'),
      unknown: () => silent
        ? t(': cannot be confirmed now, because nobody looked', '：当前无法确认，因为没有进行检查')
        : t(': cannot be confirmed now; it gave no answer over HTTPS on this host', '：当前无法确认，在宿主上经 HTTPS 访问时没有应答'),
      lost: () => t(': the site was changed after the repair, for example written again by a panel, and no longer sends the private proof. Repair again.', '：站点在修复后被改动（例如面板重新生成了配置），不再发送私有证明，请重新修复。'),
      left: () => t(': not repaired, left as it was. ', '：未修复，保持原样。') + jobErrorText(code, lang)
    }[state]()))
    if (now && (count('unknown') || (now === 'unconfirmed' && !domains.some(item => item.state === 'holds')))) {
      lines.push(silent || !count('unknown')
        ? t('This alone is no reason to repair again: the task service on the host does not run or reports nothing, so the sites are not looked at. Run “electerm-captcha status” on the host to see what holds now.', '这本身不代表需要重新修复：宿主任务服务没有运行或没有报告，因此未检查站点。请在宿主上运行“electerm-captcha status”查看当前状态。')
        : t('A missing answer alone is no reason to repair again: check that Nginx runs and that the site opens. The host looks again every minute.', '没有应答本身不代表需要重新修复：请确认 Nginx 正在运行且站点可以打开。宿主每分钟会重新检查。'))
    }
  }
  const parts = [
    [count('holds'), t(' verified', ' 个已验证')],
    [count('unknown'), t(' not confirmed', ' 个无法确认')],
    [count('lost'), t(' no longer in force', ' 个已失效')],
    [count('left'), t(' not repaired', ' 个未修复')]
  ].filter(([n]) => n).map(([n, words]) => n + words)
  const checked = agent.proof?.checked ? t(' (checked ', '（检查时间：') + when(agent.proof.checked, lang) + t(')', '）') : ''
  const present = {
    undone: t('the original proxy configuration has been restored', '已恢复原始代理配置'),
    verified: count('left') ? parts.join(t(', ', '，')) : t('verified on every domain', '全部域名已验证'),
    lost: parts.join(t(', ', '，')),
    unconfirmed: count('unknown') ? parts.join(t(', ', '，')) : t('not confirmed', '无法确认')
  }[now]
  return {
    type: ['failed', 'stuck'].includes(then) ? 'error' : now === 'undone' ? 'info' : now === 'verified' && !count('left') ? (then === 'resolved' ? 'info' : 'success') : 'warning',
    title: titles[now === 'undone' ? now : then],
    now: now && { state: now, text: t('Now: ', '当前：') + present + checked },
    lines
  }
}

export function RepairOutcome({ agent, lang, action, closable, onClose }) {
  const t = (en, cn) => lang === 'zh' ? cn : en
  const { type, title, now, lines } = repairOutcome(agent, t, lang)
  const details = (
    <>
      {now && <div data-repair-now={now.state}><Tag color={colors[now.state]} className="console-repair-now">{now.text}</Tag></div>}
      {lines.map(line => <div key={line}>{line}</div>)}
      {action}
    </>
  )
  return <Alert className="console-repair-result" data-repair-result={type} type={type} showIcon closable={closable} onClose={onClose} message={title} description={details} />
}

export function RepairProgress({ agent, lang }) {
  const t = (en, cn) => lang === 'zh' ? cn : en
  return <Alert type="info" showIcon message={agent.phase ? t('Proxy repair: ', '代理修复：') + phaseText(agent.phase, t) : t('Repair queued', '修复任务已提交')} description={t('It runs on the host and goes on without this page. Electerm restarts, and a second time if the check fails and the change is undone; each restart signs you out. Do not submit another repair.', '任务在宿主上执行，不依赖本页面。期间 Electerm 会重启；若验证未通过，撤销修改时会再重启一次，每次重启都需要重新登录。请勿重复提交。')} />
}

// Above every page of the console: this deployment's repair, while it runs
// and once after it ended.
export function RepairNotice({ job, host, lang, onOpen }) {
  const t = (en, cn) => lang === 'zh' ? cn : en
  if (!job.announce) return null
  const deployment = host?.mode === 'docker'
    ? 'Docker' + (host.service ? ' · ' + host.service : '') + (host.compose ? ' · ' + host.compose : '')
    : t('Source installation', '源码部署')
  return (
    <section className="console-repair-notice" aria-label={t('Result of the proxy repair', '代理修复结果')}>
      <div className="plus-security-muted">{t('This deployment: ', '本部署：')}{deployment}{' · ' + window.location.hostname}</div>
      {repairing(job.agent)
        ? <RepairProgress agent={job.agent} lang={lang} />
        : <RepairOutcome agent={job.agent} lang={lang} closable onClose={job.close} action={onOpen && <Button size="small" onClick={onOpen}>{t('Open Access protection', '打开访问防护')}</Button>} />}
    </section>
  )
}
