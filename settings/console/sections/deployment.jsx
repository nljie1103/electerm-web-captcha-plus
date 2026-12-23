// Read-only host settings, where this deployment really lives and the Tianai runtime.
import React from 'react'
import { Alert, Input, Tag } from 'antd'
import { deploymentDescriptions } from '../../deployment-descriptions.js'
import { useConsole } from '../context.js'

// The host agent rewrites its record at least every 15 minutes.
const agentStaleMs = 30 * 60_000
const environmentNames = {
  supported: ['Supported location', '位置受支持'],
  protected_environment: ['BaoTa-managed directory', '宝塔管理目录'],
  unknown: ['Not verified', '未确认']
}
const reasons = {
  'environment-not-recorded': ['The host has not recorded this container yet.', '宿主尚未记录此容器。'],
  'environment-stale': ['The host record belongs to another container (a copy or an older container). It is refreshed by this deployment\'s host agent.', '宿主记录属于其他容器（副本或旧容器），由本部署的宿主代理更新。'],
  'environment-unreadable': ['The host record cannot be read.', '无法读取宿主记录。'],
  'path-unresolved': ['The deployment directory cannot be resolved.', '无法解析部署目录。'],
  'environment-error': ['The environment check failed.', '环境检查失败。']
}

function when(value, lang) {
  if (!value) return '—'
  try {
    return new Date(value).toLocaleString(lang === 'zh' ? 'zh-CN' : 'en-US')
  } catch {
    return '—'
  }
}

function EnvironmentStatus({ environment: e, lang, t }) {
  if (!e) return null
  const docker = e.mode === 'docker'
  const agentFresh = docker && e.checkedAt && Date.now() - e.checkedAt < agentStaleMs
  return (
    <>
      <div className="plus-security-heading"><h3>{t('Deployment location', '部署位置')}</h3><Tag color={e.state === 'supported' ? 'green' : e.state === 'protected_environment' ? 'orange' : 'default'}>{t(...(environmentNames[e.state] || [e.state, e.state]))}</Tag></div>
      {e.state === 'protected_environment' && <Alert type="warning" showIcon message={t('This deployment is inside ' + e.baota?.root + ', a directory tree BaoTa resets permissions on. CAPTCHA Plus and the remote CAPTCHA providers work here; the built-in Tianai provider is not supported and stays disabled. Deploy Electerm Web outside that tree to use Tianai.', '此部署位于宝塔会定期重置权限的目录 ' + e.baota?.root + ' 内。CAPTCHA Plus 与远程验证码可正常使用；内置天爱在此不受支持，保持禁用。如需天爱，请将 Electerm Web 部署在该目录之外。')} />}
      {e.state === 'unknown' && <Alert type="info" showIcon message={t('The location could not be verified, so the built-in Tianai provider stays disabled. ', '无法确认部署位置，内置天爱保持禁用。') + t(...(reasons[e.reason] || [e.reason || '', e.reason || '']))} />}
      {e.conflict && <Alert type="error" showIcon message={t('Another Compose file or host agent manages this container: ', '另一个 Compose 文件或宿主代理在管理此容器：') + [...(e.conflict.configFiles || []), ...(e.conflict.agents || []).map(a => a.unit + ' (' + a.compose + ')')].join(', ') + t('. Remove the deployment that is no longer used.', '。请移除不再使用的部署。')} />}
      <dl className="plus-runtime-status">
        <dt>{t('Deployment directory', '部署目录')}</dt><dd>{e.path || '—'}</dd>
        <dt>{t('Canonical path', '真实路径')}</dt><dd>{e.canonical || '—'}{e.symlinked ? ' · ' + t('reached through a symbolic link', '经由符号链接') : ''}</dd>
        <dt>{t('BaoTa', '宝塔')}</dt><dd>{e.baota ? (e.baota.present ? t('detected', '已检测到') + (e.baota.root ? ' · ' + t('protected tree', '受管目录') + ' ' + e.baota.root : ' · ' + t('outside its protected trees', '不在其受管目录内')) : t('not detected', '未检测到')) : '—'}</dd>
        {docker && <><dt>{t('Compose project', 'Compose 项目')}</dt><dd>{e.identity ? (e.identity.project || '—') + ' / ' + (e.identity.service || '—') : '—'}</dd></>}
        {docker && <><dt>{t('Compose file', 'Compose 文件')}</dt><dd>{e.identity?.configFiles?.length ? e.identity.configFiles.join(', ') : e.compose || '—'}{e.ownership === 'foreign' ? ' · ' + t('not this deployment\'s file', '非本部署的文件') : ''}</dd></>}
        {docker && <><dt>{t('Mounts', '挂载')}</dt><dd>{e.mounts?.length ? e.mounts.map(m => <div key={m.destination}>{m.source} → {m.destination}</div>) : '—'}</dd></>}
        {docker && <><dt>{t('Host agent', '宿主代理')}</dt><dd>{e.checkedAt ? (agentFresh ? t('reporting', '运行中') : t('no recent report', '近期无报告')) + ' · ' + when(e.checkedAt, lang) : t('no report', '无报告')}</dd></>}
        {!docker && <><dt>{t('Checked', '检查时间')}</dt><dd>{when(e.checkedAt, lang)}</dd></>}
      </dl>
    </>
  )
}

export default function DeploymentSection() {
  const { activeSection, data, lang, renderReveal, revealed, t } = useConsole()
  return (
    <>
      <section className="plus-security-section" hidden={activeSection !== 'deployment'}>
        <div className="plus-security-heading"><h3>{t('Host settings', '宿主启动参数')}</h3><Tag>{t('Read only', '只读')}</Tag></div>
        <p className="plus-security-muted">{t('Change these parameters on the host. Private values are hidden by default; enter the current password to view them individually.', '这些参数需在宿主修改。私有值默认隐藏，输入当前密码后可逐项查看。')}</p>
        <div className="plus-security-grid">{Object.entries(data.deployment || {}).map(([key, item]) => <div className="plus-security-field" key={key}><label>{key}</label><Input aria-label={key} readOnly value={revealed?.field === key ? revealed.value : Object.hasOwn(item, 'value') ? item.value || t('Unset', '未设置') : item.configured ? t('Configured (hidden)', '已配置（隐藏）') : t('Unset', '未设置')} />{!Object.hasOwn(item, 'value') && item.configured && renderReveal(key)}<span className="plus-security-field-meta">{deploymentDescriptions[key] && t(...deploymentDescriptions[key])}</span></div>)}</div>
        <EnvironmentStatus environment={data.environment} lang={lang} t={t} />
        <div className="plus-security-heading"><h3>{t('Tianai runtime', '天爱运行环境')}</h3><Tag>{data.tianaiService?.mode === 'embedded' ? (data.tianaiService.running ? t('Running', '运行中') : t('Not running', '未运行')) : t('External', '外部服务')}</Tag></div>
        <p className="plus-security-muted">{t('Managed Java starts on demand; idle sleep and its details are on the CAPTCHA page. Reload to check current status.', '内置 Java 按需启动；空闲休眠设置与详细状态见“验证码”页。刷新配置可查看最新状态。')}</p>
      </section>
    </>
  )
}
