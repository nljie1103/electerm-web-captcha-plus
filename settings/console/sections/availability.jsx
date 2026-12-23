// CAPTCHA availability (health monitoring, recovery and per-slot failover)
// and the built-in Tianai runtime. Shown on the CAPTCHA page.
import React, { useEffect, useState } from 'react'
import { Alert, Button, Input, Select, Space, Switch, Table, Tag } from 'antd'
import { useConsole } from '../context.js'

const stateColors = { HEALTHY: 'green', SLEEPING: 'blue', STARTING: 'processing', DEGRADED: 'orange', RECOVERING: 'orange', UNAVAILABLE: 'red', CONFIG_ERROR: 'red', RESTRICTED: 'red', UNKNOWN: 'default' }
const stateNames = {
  UNKNOWN: ['Unknown', '未知'],
  HEALTHY: ['Healthy', '正常'],
  SLEEPING: ['Sleeping', '休眠'],
  STARTING: ['Starting', '启动中'],
  DEGRADED: ['Degraded', '异常（观察中）'],
  UNAVAILABLE: ['Unavailable', '不可用'],
  RECOVERING: ['Recovering', '恢复中'],
  CONFIG_ERROR: ['Configuration error', '配置错误'],
  RESTRICTED: ['Not supported in this environment', '此环境不支持']
}
const runtimeNames = {
  running: ['Running', '运行中'],
  sleeping: ['Sleeping', '休眠'],
  starting: ['Starting', '启动中'],
  stopping: ['Stopping', '停止中'],
  error: ['Error', '错误'],
  disabled: ['Disabled', '未启用'],
  restricted: ['Not supported here', '此环境不支持']
}
// Tianai support (runtime/managed-tianai.js supportState).
const supportNames = {
  supported: ['Supported', '支持'],
  protected_environment: ['Not supported: BaoTa-managed directory', '不支持：宝塔管理目录'],
  restricted: ['Not selected for login', '登录未选用'],
  unavailable: ['Unavailable', '不可用'],
  permission_denied: ['Permission denied', '权限被拒绝'],
  runtime_missing: ['Java runtime missing', '缺少 Java 运行时'],
  integrity_failed: ['Integrity check failed', '完整性校验失败'],
  unknown: ['Environment not verified', '环境未确认']
}
const supportColors = { supported: 'green', restricted: 'default', unknown: 'default' }
const providerNames = {
  'tianai': ['Tianai', '天爱'],
  'turnstile': ['Cloudflare Turnstile', 'Cloudflare Turnstile'],
  'hcaptcha': ['hCaptcha', 'hCaptcha'],
  'recaptcha': ['reCAPTCHA', 'reCAPTCHA'],
  'renderer:native': ['Fallback renderer (native)', '备用渲染器（原生）'],
  'renderer:js': ['Fallback renderer (pure JavaScript)', '备用渲染器（纯 JavaScript）']
}
const idleChoices = ['5', '10', '15', '30', '60', '120']
// runtime/java.js diagnosis codes: why no Java could run.
const javaProblems = {
  'java-missing': ['Java runtime missing', '缺少 Java 运行时'],
  'java-permission-denied': ['Java cannot be executed (permission denied)', 'Java 无法执行（权限被拒绝）'],
  'directory-traversal-denied': ['A runtime directory cannot be entered (permissions)', '运行时目录无法进入（权限）'],
  'unsupported-architecture': ['Java is built for another CPU architecture', 'Java 与本机 CPU 架构不符'],
  'unsupported-version': ['Java version too old', 'Java 版本过低'],
  'libraries-missing': ['Java libraries missing', '缺少 Java 依赖库'],
  'startup-timeout': ['Java did not answer in time', 'Java 未在规定时间内响应'],
  'startup-failed': ['Java failed to start', 'Java 启动失败'],
  'runtime-unverified': ['Bundled Java has no integrity record (run the installer update)', '内置 Java 缺少完整性记录（请运行安装器更新）'],
  'integrity-failed': ['Bundled Java differs from its verified archive (run the installer update)', '内置 Java 与已验证的安装包不一致（请运行安装器更新）']
}
const javaSources = { bundled: ['bundled', '内置'], JAVA_HOME: ['JAVA_HOME', 'JAVA_HOME'], system: ['system', '系统'] }
const stopReasons = {
  idle: ['idle sleep', '空闲休眠'],
  exited: ['exited unexpectedly', '异常退出'],
  restart: ['recovery restart', '恢复重启'],
  disabled: ['Tianai not selected', '未选用天爱'],
  shutdown: ['extension stopped', '扩展停止'],
  environment: ['not supported in this environment', '此环境不支持']
}
const advanced = [
  ['CAPTCHA_HEALTH_INTERVAL_SECONDS', 'Check interval (seconds)', '检测间隔（秒）'],
  ['CAPTCHA_HEALTH_TIMEOUT_SECONDS', 'Check timeout (seconds)', '检测超时（秒）'],
  ['CAPTCHA_FAILURE_THRESHOLD', 'Failures before unavailable', '判定不可用的连续失败次数'],
  ['CAPTCHA_RECOVERY_THRESHOLD', 'Successes before restoring', '恢复原验证码所需连续成功次数'],
  ['CAPTCHA_RECOVERY_ATTEMPTS', 'Recovery attempts per window', '每个周期内的恢复尝试次数'],
  ['CAPTCHA_RECOVERY_COOLDOWN_SECONDS', 'Recovery window (seconds)', '恢复尝试周期（秒）']
]

function when(value, lang) {
  if (!value) return '—'
  try {
    return new Date(value).toLocaleString(lang === 'zh' ? 'zh-CN' : 'en-US')
  } catch {
    return '—'
  }
}

export default function AvailabilitySection() {
  const { activeSection, busy, confirmAction, data, lang, policy, selectedProviders, t, update } = useConsole()
  const [health, setHealth] = useState(null)
  const [loading, setLoading] = useState(false)
  const [failed, setFailed] = useState(false)
  const visible = activeSection === 'captcha'
  const refresh = async () => {
    setLoading(true)
    try {
      const response = await fetch('api/health', { credentials: 'same-origin', cache: 'no-store' })
      if (!response.ok) throw new Error('health')
      setHealth(await response.json())
      setFailed(false)
    } catch {
      setFailed(true)
    } finally {
      setLoading(false)
    }
  }
  useEffect(() => {
    if (!visible) return undefined
    refresh()
    const timer = setInterval(refresh, 15000)
    return () => clearInterval(timer)
  }, [visible])
  const flag = key => policy[key] === '1'
  const monitor = flag('CAPTCHA_HEALTH_MONITOR')
  const runtime = health?.tianai || (data.tianaiService?.mode === 'embedded' ? data.tianaiService : null)
  const embedded = data.tianaiService?.mode === 'embedded'
  const idle = idleChoices.includes(policy.TIANAI_IDLE_MINUTES) ? policy.TIANAI_IDLE_MINUTES : (policy.TIANAI_IDLE_MINUTES || '15')
  const rows = Object.entries(health?.providers || {}).map(([id, s]) => ({ key: id, id, ...s }))
  return (
    <>
      {embedded && (
        <section className="plus-security-section" hidden={!visible}>
          <div className="plus-security-heading">
            <h3>{t('Tianai runtime', '天爱运行时')}</h3>
            {runtime?.state && <Tag color={runtime.state === 'running' ? 'green' : runtime.state === 'error' ? 'red' : runtime.state === 'sleeping' ? 'blue' : 'default'}>{t(...(runtimeNames[runtime.state] || [runtime.state, runtime.state]))}</Tag>}
          </div>
          {runtime?.support && runtime.support.state !== 'supported' && <Alert type={['protected_environment', 'unknown', 'restricted'].includes(runtime.support.state) ? 'info' : 'error'} showIcon message={t('Tianai: ', '天爱：') + t(...(supportNames[runtime.support.state] || [runtime.support.state, runtime.support.state])) + (runtime.support.reason ? ' (' + runtime.support.reason + ')' : '') + (runtime.support.state === 'protected_environment' ? t('. BaoTa resets permissions in this directory tree, so the built-in Tianai provider stays disabled here. The other providers are not affected.', '。宝塔会重置此目录树的权限，内置天爱在此保持禁用；其他验证码不受影响。') : '')} />}
          <p className="plus-security-muted">{t('The built-in Tianai service is a Java process started by the extension. With idle sleep on, it stops after the chosen idle time and starts again when a login page needs it; the first CAPTCHA then takes a few seconds.', '内置天爱服务是由扩展启动的 Java 进程。开启空闲休眠后，空闲达到设定时间会自动停止，登录页需要时再自动启动，首次加载验证码需要几秒钟。')}</p>
          <Space wrap>
            <Switch aria-label={t('Idle sleep', '空闲休眠')} checked={flag('TIANAI_IDLE_SLEEP')} disabled={busy} onChange={v => update('TIANAI_IDLE_SLEEP', v ? '1' : '0')} />
            <span>{t('Idle sleep', '空闲休眠')}</span>
            <Select
              aria-label={t('Idle time before sleep', '休眠前的空闲时间')}
              disabled={busy || !flag('TIANAI_IDLE_SLEEP')}
              style={{ minWidth: 150 }}
              value={idle}
              onChange={v => update('TIANAI_IDLE_MINUTES', v)}
              options={[...new Set([...idleChoices, idle])].map(v => ({ value: v, label: t(v + ' minutes', v + ' 分钟') }))}
            />
          </Space>
          {!flag('TIANAI_IDLE_SLEEP') && <p className="plus-security-muted">{t('Sleep off: the service stays running and is restarted automatically if it exits.', '休眠关闭：服务常驻运行，异常退出后自动重启。')}</p>}
          {runtime && (
            <dl className="plus-runtime-status">
              {runtime.support && <><dt>{t('Support', '支持情况')}</dt><dd><Tag color={supportColors[runtime.support.state] || 'red'}>{t(...(supportNames[runtime.support.state] || [runtime.support.state, runtime.support.state]))}</Tag></dd></>}
              <dt>{t('Last activity', '最近活动')}</dt><dd>{when(runtime.lastActivity, lang)}</dd>
              <dt>{t('Last start', '最近启动')}</dt><dd>{when(runtime.lastStart, lang)}</dd>
              <dt>{t('Last ready', '最近就绪')}</dt><dd>{when(runtime.lastReady, lang)}</dd>
              <dt>{t('Last error', '最近错误')}</dt><dd>{runtime.lastError ? runtime.lastError.code + ' · ' + when(runtime.lastError.at, lang) : '—'}</dd>
              <dt>{t('Java', 'Java')}</dt><dd>{runtime.runtime?.version ? 'Java ' + runtime.runtime.version + ' · ' + t(...(javaSources[runtime.runtime.source] || [runtime.runtime.source, runtime.runtime.source])) + ' · ' + runtime.runtime.arch : runtime.java?.code ? t(...(javaProblems[runtime.java.code] || [runtime.java.code, runtime.java.code])) + (runtime.java.source ? ' (' + t(...(javaSources[runtime.java.source] || [runtime.java.source, runtime.java.source])) + ')' : '') : '—'}</dd>
              {runtime.runtime?.bundled ? <><dt>{t('Bundled Java', '内置 Java')}</dt><dd>{t(...(javaProblems[runtime.runtime.bundled] || [runtime.runtime.bundled, runtime.runtime.bundled]))}</dd></> : null}
              <dt>{t('Last CAPTCHA generated', '最近生成验证码')}</dt><dd>{when(runtime.lastGenerated, lang)}</dd>
              <dt>{t('Last stop', '最近停止')}</dt><dd>{runtime.lastStop ? t(...(stopReasons[runtime.lastStop.reason] || [runtime.lastStop.reason, runtime.lastStop.reason])) + ' · ' + when(runtime.lastStop.at, lang) : '—'}</dd>
              <dt>{t('Recovery attempts', '恢复尝试')}</dt><dd>{runtime.recoveries?.attempts ? runtime.recoveries.attempts + (runtime.recoveries.last ? ' · ' + (runtime.recoveries.last.ok ? t('last succeeded', '最近一次成功') : t('last failed', '最近一次失败') + ' (' + runtime.recoveries.last.code + ')') + ' · ' + when(runtime.recoveries.last.at, lang) : '') : '0'}</dd>
              <dt>{t('Outstanding challenges', '未完成的验证')}</dt><dd>{runtime.outstanding ?? 0}</dd>
              {runtime.memoryKb ? <><dt>{t('Memory', '内存')}</dt><dd>{Math.round(runtime.memoryKb / 1024) + ' MiB'}</dd></> : null}
            </dl>
          )}
          {!selectedProviders.includes('tianai') && <p className="plus-security-muted">{t('Tianai is not selected for login, so the service is not started.', '登录未选用天爱，服务不会启动。')}</p>}
        </section>
      )}
      <section className="plus-security-section" hidden={!visible}>
        <div className="plus-security-heading">
          <h3>{t('Availability and fallback', '可用性与备用验证')}</h3>
          <Switch aria-label={t('Health monitoring', '健康监测')} checked={monitor} disabled={busy} onChange={v => update('CAPTCHA_HEALTH_MONITOR', v ? '1' : '0')} />
        </div>
        <p className="plus-security-muted">{t('Checks CAPTCHA services in the background. A service that cannot be reached is reported as unavailable; a wrong answer is never treated as an outage.', '在后台检测验证码服务。无法访问的服务记为不可用；用户答错不会被视为服务故障。')}</p>
        <Space direction="vertical" style={{ width: '100%' }}>
          <Space><Switch aria-label={t('Automatic recovery', '自动恢复')} checked={flag('CAPTCHA_AUTO_RECOVERY')} disabled={busy || !monitor} onChange={v => update('CAPTCHA_AUTO_RECOVERY', v ? '1' : '0')} />{t('Automatic recovery (restart the built-in Tianai service, limited attempts)', '自动恢复（重启内置天爱服务，次数受限）')}</Space>
          <Space>
            <Switch
              aria-label={t('Fallback to character CAPTCHA', '切换为备用字符验证码')}
              checked={flag('CAPTCHA_FAILOVER')}
              disabled={busy || !monitor}
              onChange={async (v) => {
                if (v && !await confirmAction(t('Enable fallback? While a service is unavailable, its slot is replaced by a character CAPTCHA, which is weaker against automated attacks. Every other slot is still required.', '启用备用验证？服务不可用期间，对应验证项会临时替换为字符验证码，其抗自动化能力较弱；其他验证项仍须全部通过。'), true)) return
                update('CAPTCHA_FAILOVER', v ? '1' : '0')
              }}
            />
            {t('Replace an unavailable CAPTCHA with a character CAPTCHA', '验证码服务不可用时临时替换为字符验证码')}
          </Space>
        </Space>
        {flag('CAPTCHA_FAILOVER') && <Alert type="warning" showIcon message={t('Fallback is weaker than the original CAPTCHA. It applies only to the unavailable slot and ends after the service passes several consecutive checks. Tencent and GeeTest are never replaced.', '备用字符验证码的强度低于原验证码。仅替换不可用的验证项，服务连续通过多次检测后自动恢复。腾讯与极验不会被替换。')} />}
        <div className="console-limit-grid">
          {advanced.map(([key, en, cn]) => (
            <label key={key}>{t(en, cn)}<Input aria-label={t(en, cn)} type="number" min={1} value={policy[key] || ''} disabled={busy || !monitor} onChange={e => update(key, e.target.value)} /></label>
          ))}
        </div>
        <div className="plus-security-heading">
          <h4>{t('Current status', '当前状态')}</h4>
          <Button size="small" loading={loading} onClick={refresh}>{t('Refresh', '刷新')}</Button>
        </div>
        {failed && <Alert type="error" showIcon message={t('Status could not be loaded.', '无法读取状态。')} />}
        {health && rows.length === 0 && <p className="plus-security-muted">{monitor ? t('No monitored service in the saved configuration.', '已保存的配置中没有受监测的服务。') : t('Health monitoring is off.', '健康监测已关闭。')}</p>}
        {rows.length > 0 && (
          <Table
            size="small"
            pagination={false}
            scroll={{ x: 'max-content' }}
            dataSource={rows}
            columns={[
              { title: t('Service', '服务'), dataIndex: 'id', render: id => t(...(providerNames[id] || [id, id])) },
              { title: t('State', '状态'), dataIndex: 'state', render: (s, row) => <Space size={4}><Tag color={stateColors[s] || 'default'}>{t(...(stateNames[s] || [s, s]))}</Tag>{row.failover && <Tag color="gold">{t('Fallback active', '备用中')}</Tag>}</Space> },
              { title: t('Last check', '最近检测'), dataIndex: 'lastCheck', render: v => when(v, lang) },
              { title: t('Last successful check', '最近成功检测'), dataIndex: 'lastOk', render: v => when(v, lang) },
              { title: t('Last failure', '最近失败'), dataIndex: 'lastFailure', render: (v, row) => v ? when(v, lang) + (row.code ? ' · ' + row.code : '') : '—' }
            ]}
          />
        )}
        <p className="plus-security-muted">{t('Changes take effect after saving. The status table shows the running service, not unsaved changes.', '修改在保存后生效；状态表反映正在运行的服务，不包含未保存的修改。')}</p>
      </section>
    </>
  )
}
