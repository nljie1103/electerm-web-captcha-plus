// CAPTCHA selection, provider credentials and provider tests.
import React from 'react'
import { Alert, Button, Checkbox, Collapse, Radio, Select, Space, Tag } from 'antd'
import NativeTest from '../../native-test.jsx'
import TestWatch from '../../test-watch.jsx'
import NumberField from '../number-field.jsx'
import { providerFields, providers } from '../../../ui/security-form-fields.js'
import { useConsole } from '../context.js'

export default function CaptchaSection() {
  const { activeSection, beginCaptchaTest, busy, call, captchaTest, clearCaptchaTest, commercialTest, data, hideRevealed, invalidTianai, lang, policy, providerTitle, renderProvider, selectedProviders, selectedTianai, setPatch, setTestMessage, setTestProvider, t, testMessage, testProvider, testWindow, update } = useConsole()
  const temporaryNames = providers.filter(([id]) => data.temporaryCaptcha?.providers.includes(id)).map(([, en, cn]) => t(en, cn))
  return (
    <>
      <section className="plus-security-section" hidden={activeSection !== 'captcha'}>
        <div className="plus-security-heading"><h3>{t('Human verification', '人机验证码')}</h3><Tag>{selectedProviders.length ? t(selectedProviders.length + ' selected', '已选择 ' + selectedProviders.length + ' 种') : t('Off', '未启用')}</Tag></div>
        <p className="plus-security-muted">{t('All selected providers must pass. No selection disables CAPTCHA.', '支持多选，所选平台必须全部通过；不选择则关闭验证码。')}</p>
        {data.temporaryCaptcha && (
          <Alert
            type="warning"
            showIcon
            message={t('Temporary change in force', '临时更改生效中')}
            description={t(
              temporaryNames.join(', ') + ' switched off in the host terminal until ' + new Date(data.temporaryCaptcha.expiresAt).toLocaleString() + ', then switched on again by itself. Saving another selection here replaces that: nothing comes back by itself any more.',
              '已在宿主终端临时停用 ' + temporaryNames.join('、') + '，' + new Date(data.temporaryCaptcha.expiresAt).toLocaleString() + ' 自动恢复。在此保存其他选择会取代临时更改，届时不再自动恢复。'
            )}
          />
        )}
        <Select
          mode="multiple"
          aria-label={t('CAPTCHA providers', '验证码平台')}
          disabled={busy}
          style={{ width: '100%' }}
          value={selectedProviders}
          placeholder={t('Select CAPTCHA providers', '请选择验证码平台')}
          options={providers.map(([value, en, cn]) => ({ value, label: t(en, cn) }))}
          onChange={(values) => {
            setPatch((previous) => {
              const next = { ...previous, CAPTCHA_TYPE: values.join(',') || 'none' }
              if (!values.includes('tianai') && next.TIANAI_TYPE === '') delete next.TIANAI_TYPE
              return next
            })
          }}
        />
        <NumberField
          field="CAPTCHA_VALIDITY_SECONDS"
          label={t('CAPTCHA Verification Validity Period', '验证码验证有效期')}
          unit={t('seconds', '秒')}
          description={t('The period during which a successfully completed CAPTCHA verification remains valid before the user must verify again. Default: 120 seconds. The same for every provider; each CAPTCHA expires and is repeated on its own. With several CAPTCHAs, allow enough time to complete them all.', '验证码验证通过后，在此时间内保持有效。超过有效期后，需要重新完成对应验证码验证。默认：120 秒。所有平台统一适用，各验证码独立过期、独立重试；同时启用多个验证码时，请预留足够时间完成全部验证。')}
          value={policy.CAPTCHA_VALIDITY_SECONDS}
          disabled={busy}
          onChange={update}
          t={t}
        />
        {selectedProviders.includes('slider') && <Alert type="warning" showIcon message={t('Legacy slider is for compatibility only; prefer Tianai or a commercial CAPTCHA.', '旧滑块仅用于兼容，建议优先使用天爱或商业验证码。')} />}
        {selectedProviders.includes('tianai') && data.tianaiService?.available && <Alert type="info" showIcon message={data.tianaiService.mode === 'embedded' ? t('Built-in Tianai · starts automatically', '内置天爱 · 自动启动，无需额外部署') : t('External Tianai service', '外部天爱服务')} />}
        {selectedProviders.includes('tianai') && ['protected_environment', 'unknown'].includes(data.tianaiService?.support?.state) && <Alert type="warning" showIcon message={data.tianaiService.support.state === 'protected_environment' ? t('The built-in Tianai is not supported in this deployment directory', '当前部署目录不支持内置天爱') : t('Whether this deployment directory supports the built-in Tianai cannot be determined', '无法确认当前部署目录是否支持内置天爱')} description={data.tianaiService.support.state === 'protected_environment' ? t('BaoTa/aaPanel regularly resets the file permissions in this directory, so the bundled Java may stop working. Choose another CAPTCHA; the others are not affected.', '宝塔会定期重设此目录的文件权限，可能导致内置 Java 无法运行。请改用其他验证码，其他验证码不受此限制。') : t('The built-in Tianai stays off until its location is known. Choose another CAPTCHA.', '在确认位置之前，内置天爱保持停用。请选择其他验证码。')} />}
        {selectedProviders.includes('tianai') && !data.tianaiService?.available && !['protected_environment', 'unknown'].includes(data.tianaiService?.support?.state) && <Alert type="error" showIcon message={t('The Tianai runtime cannot be used', '天爱运行时无法使用')} description={t('Before enabling Tianai, run electerm-captcha on the host and choose Component Management → Tianai CAPTCHA Runtime → Install or Repair.', '启用天爱前，请在宿主机运行 electerm-captcha，选择“组件管理 → 天爱验证码运行时 → 安装或修复”。')} />}
        {selectedProviders.includes('tianai') && (
          <div className="plus-security-subsection">
            <h4>{t('Tianai challenge types', '天爱验证码类型')}</h4>
            <Checkbox.Group
              disabled={busy}
              value={selectedTianai}
              options={[
                { value: 'SLIDER', label: t('Slider puzzle', '滑块拼图') },
                { value: 'ROTATE', label: t('Rotation', '旋转验证') },
                { value: 'CONCAT', label: t('Reconstruction', '滑动还原') },
                { value: 'WORD_IMAGE_CLICK', label: t('Word click', '文字点选') },
                { value: 'POW', label: t('Proof of work', '工作量证明') }
              ]}
              onChange={values => update('TIANAI_TYPE', values.join(','))}
            />
            {invalidTianai && <Alert type="error" message={t('Choose at least one type', '至少选择一种天爱验证码')} />}
            <Radio.Group disabled={busy} value={policy.TIANAI_MODE || 'random'} onChange={e => update('TIANAI_MODE', e.target.value)}>
              <Radio value="random">{t('Random one', '随机一种')}</Radio>
              <Radio value="all">{t('All selected', '全部通过')}</Radio>
            </Radio.Group>
            <p className="plus-security-muted">{t('The Java service is configured by the host administrator.', '天爱 Java 服务地址及共享密钥由服务器管理员配置。')}</p>
          </div>
        )}
        {providers.filter(([id]) => selectedProviders.includes(id) && providerFields[id]).map(provider => (
          <div className="plus-security-subsection" key={provider[0]}>
            {providerTitle(provider)}
            {renderProvider(provider[0])}
          </div>
        ))}
        <Collapse
          ghost
          items={providers.filter(([id]) => !selectedProviders.includes(id) && providerFields[id]).map(provider => ({
            key: provider[0],
            label: providerTitle(provider),
            children: renderProvider(provider[0])
          }))}
          onChange={() => hideRevealed()}
        />
        <p className="plus-security-muted">{t('Configured means values are present, not that verification succeeded. Hidden fields can be viewed individually after password verification.', '字段齐全仅表示已填写，不代表验证成功。隐藏字段可验证密码后逐项查看。')}</p>
        <Space wrap>
          <Select
            aria-label={t('Provider to test', '测试验证码平台')}
            value={testProvider}
            disabled={busy || !!captchaTest || testWindow}
            style={{ minWidth: 210 }}
            onChange={(value) => {
              setTestProvider(value)
              setTestMessage(null)
            }}
            options={[{ value: '', label: t('Current login combination', '当前登录组合') }, ...providers.map(([value, en, cn]) => ({ value, label: t(en, cn) }))]}
          />
          <Button disabled={busy || !!captchaTest || testWindow} onClick={beginCaptchaTest}>{t('Test saved CAPTCHA', '测试已保存验证码')}</Button>
        </Space>
        {commercialTest && <Alert type="warning" showIcon message={t('Third-party SDK trust', '第三方 SDK 信任风险')} description={t('The vendor SDK runs in a separate test window: it cannot read this page or reach the settings API. Only saved settings are tested, and a test never signs anybody in.', '官方 SDK 在独立的测试窗口中运行，无法读取本页面，也无法访问设置接口。仅测试已保存的配置，测试结果不会用于登录。')} />}

        {testMessage && <Alert type={testMessage.type} message={testMessage.text} showIcon />}
        {testWindow && (
          <div className="plus-security-subsection plus-security-captcha-test">
            <TestWatch provider={testProvider} lang={lang} call={call} />
            <Button disabled={busy} onClick={clearCaptchaTest}>{t('Close test', '结束测试')}</Button>
          </div>
        )}
        {captchaTest && (
          <div className="plus-security-subsection plus-security-captcha-test">
            <Alert type="info" message={t('Complete the challenge. The server then verifies it; the sign-in policy does not change.', '完成验证码后由服务端核验，不改变当前登录策略。')} />
            <NativeTest key={captchaTest.requestId} challenge={captchaTest} lang={lang} call={call} />
            <Button disabled={busy} onClick={clearCaptchaTest}>{t('Cancel test', '取消测试')}</Button>
          </div>
        )}
      </section>
    </>
  )
}
