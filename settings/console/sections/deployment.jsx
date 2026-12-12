// Read-only host settings and the Tianai runtime.
import React from 'react'
import { Input, Tag } from 'antd'
import { deploymentDescriptions } from '../../deployment-descriptions.js'
import { useConsole } from '../context.js'

export default function DeploymentSection() {
  const { activeSection, data, renderReveal, revealed, t } = useConsole()
  return (
    <>
      <section className="plus-security-section" hidden={activeSection !== 'deployment'}>
        <div className="plus-security-heading"><h3>{t('Host settings', '宿主启动参数')}</h3><Tag>{t('Read only', '只读')}</Tag></div>
        <p className="plus-security-muted">{t('Change these parameters on the host. Private values are hidden by default; enter the current password to view them individually.', '这些参数需在宿主修改。私有值默认隐藏，输入当前密码后可逐项查看。')}</p>
        <div className="plus-security-grid">{Object.entries(data.deployment || {}).map(([key, item]) => <div className="plus-security-field" key={key}><label>{key}</label><Input aria-label={key} readOnly value={revealed?.field === key ? revealed.value : Object.hasOwn(item, 'value') ? item.value || t('Unset', '未设置') : item.configured ? t('Configured (hidden)', '已配置（隐藏）') : t('Unset', '未设置')} />{!Object.hasOwn(item, 'value') && item.configured && renderReveal(key)}<span className="plus-security-field-meta">{deploymentDescriptions[key] && t(...deploymentDescriptions[key])}</span></div>)}</div>
        <div className="plus-security-heading"><h3>{t('Tianai runtime', '天爱运行环境')}</h3><Tag>{data.tianaiService?.mode === 'embedded' ? (data.tianaiService.running ? t('Running', '运行中') : t('Not running', '未运行')) : t('External', '外部服务')}</Tag></div>
        <p className="plus-security-muted">{t('Managed Java starts on demand and stops after five minutes without provider activity. Reload to check current status.', '内置 Java 按需启动，五分钟无厂商操作后自动释放。刷新配置可查看最新状态。')}</p>
      </section>
    </>
  )
}
