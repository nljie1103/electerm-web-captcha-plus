// Login hostnames of the enabled commercial CAPTCHAs: what is configured,
// what a vendor confirmed, and whether this hostname may get a fallback.
import React from 'react'
import { Alert, Table, Tag } from 'antd'
import { canonicalText, hostnameAdminText, sources, states, vendorListText } from '../../hostname-text.js'
import { browserHostname, hostnameView } from '../../hostname-view.js'
import { providers } from '../../../ui/provider-names.js'
import { useConsole } from '../context.js'

const names = Object.fromEntries(providers.map(([id, en, zh]) => [id, [en, zh]]))
const colors = { expected: 'green', unauthorized: 'red', unknown: 'orange' }

export default function HostnamesSection() {
  const { activeSection, data, lang, policy, t } = useConsole()
  const report = hostnameView(data.hostnames, browserHostname(window.location))
  const rows = Object.entries(report.providers).map(([id, row]) => ({ key: id, id, ...row }))
  if (!rows.length) return null
  const time = at => new Date(at).toLocaleString(lang === 'zh' ? 'zh-CN' : 'en-US')
  const refused = rows.filter(row => row.state === 'unauthorized')
  const undecided = rows.filter(row => !row.expected.length)
  const failoverOn = policy.CAPTCHA_FAILOVER === '1'
  const limited = ['tencent', 'geetest']
  const included = policy.CAPTCHA_FAILOVER_REACHABILITY === '1'
  // Why a visitor on the current hostname would (not) get a fallback.
  const fallback = row => limited.includes(row.id) && !(failoverOn && included)
    ? t('Turned off for this provider', '未对该平台开启')
    : row.state === 'unauthorized'
      ? t('Prohibited: this hostname is not listed', '禁止：当前域名未列出')
      : row.state === 'unknown'
        ? t('Prohibited: no login hostname is configured to compare with', '禁止：未配置登录域名，无法确认授权')
        : failoverOn ? t('Only during a confirmed outage', '仅在确认平台故障期间') : t('Turned off', '未开启')
  return (
    <section className="plus-security-section" hidden={activeSection !== 'captcha'}>
      <div className="plus-security-heading"><h3>{t('Login hostnames', '登录域名')}</h3><Tag color={refused.length ? 'red' : undecided.length ? 'orange' : 'green'}>{report.current || t('Unknown', '未知')}</Tag></div>
      {refused.length > 0 && <Alert type="error" showIcon message={refused.map(row => t(...(names[row.id] || [row.id, row.id]))).join(', ')} description={t(...hostnameAdminText)} />}
      <p className="plus-security-muted">{t(...canonicalText)}</p>
      <dl className="plus-runtime-status">
        <dt>{t('Hostname in use now', '当前访问域名')}</dt><dd>{report.current || t('Unknown', '未知')}</dd>
        <dt>{t('Canonical hostname (PUBLIC_ORIGIN)', '主登录域名（PUBLIC_ORIGIN）')}</dt><dd>{report.canonical || t('Not set', '未设置')}</dd>
      </dl>
      <Table
        size="small"
        pagination={false}
        scroll={{ x: 'max-content' }}
        dataSource={rows}
        columns={[
          { title: t('Service', '服务'), dataIndex: 'id', render: id => t(...(names[id] || [id, id])) },
          {
            title: t('Expected hostnames', '预期域名'),
            dataIndex: 'expected',
            render: (list, row) => list.length
              ? list.map(({ name, confirmedAt }) => <div key={name}>{name}{confirmedAt ? ' · ' + t('confirmed by the vendor ', '平台已确认 ') + time(confirmedAt) : row.reported ? ' · ' + t('not confirmed yet', '尚未确认') : ''}</div>)
              : t('Not configured', '未配置')
          },
          { title: t('Taken from', '来源'), dataIndex: 'source', render: source => source ? t(...sources[source]) : '—' },
          { title: t('This hostname', '当前域名'), dataIndex: 'state', render: state => <Tag color={colors[state]}>{t(...states[state])}</Tag> },
          { title: t('Fallback here', '备用验证'), render: (_, row) => fallback(row) },
          { title: t('Refused visits', '已拒绝访问'), dataIndex: 'refused', render: value => value ? value.count + ' · ' + (value.hostname || '—') + ' · ' + time(value.at) : '0' }
        ]}
      />
      <ul className="plus-security-muted">
        {rows.map(row => <li key={row.id}>{t(...(names[row.id] || [row.id, row.id]))}: {t(...vendorListText[row.id])}</li>)}
      </ul>
      <p className="plus-security-muted">{t('The expected hostnames are your setting. They do not change the list at the vendor, and this console cannot read that list. A domain that reaches this server or appears in Nginx is not thereby authorized. Changes apply after saving.', '预期域名是本地设置，不会修改平台侧的授权列表，本页面也无法读取该列表。域名能访问本服务器或出现在 Nginx 中，并不代表已获得平台授权。修改在保存后生效。')}</p>
    </section>
  )
}
