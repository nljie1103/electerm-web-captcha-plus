// The audit log's events in the console's words. Availability events read
// "event:provider" (captcha/health.js healthEvents); an event without a label
// is shown as recorded.
export const eventLabels = {
  'captcha-provider-unavailable': ['CAPTCHA service unavailable', '验证码服务不可用'],
  'captcha-provider-restored': ['CAPTCHA service restored', '验证码服务已恢复'],
  'captcha-provider-config-error': ['CAPTCHA configuration error', '验证码配置错误'],
  'captcha-provider-restricted': ['CAPTCHA service not supported in this location', '此部署位置不支持该验证码服务'],
  'captcha-recovery-attempt': ['Automatic recovery attempted', '已尝试自动恢复'],
  'captcha-recovery-failed': ['Automatic recovery failed', '自动恢复失败'],
  'captcha-failover-active': ['Fallback character CAPTCHA in use', '已启用备用字符验证码'],
  'captcha-fallback-js-active': ['Pure JavaScript fallback in use', '已启用纯 JavaScript 备用验证码'],
  'captcha-fallback-failed': ['No fallback available; sign-in refused', '无可用备用验证码，已拒绝登录'],
  'captcha-failover-enabled': ['Fallback enabled by an administrator', '管理员已开启备用验证'],
  'captcha-failover-disabled': ['Fallback disabled by an administrator', '管理员已关闭备用验证'],
  'captcha-failover-suspended': ['Fallback paused: no recent evidence of an outage', '备用验证已暂停：缺少近期故障证据'],
  'captcha-failover-reachability-enabled': ['Fallback extended to Tencent and GeeTest', '备用验证已包含腾讯云验证码与极验'],
  'captcha-failover-reachability-disabled': ['Fallback no longer covers Tencent and GeeTest', '备用验证不再包含腾讯云验证码与极验'],
  // v0.15.0: the console's own door and the changes that matter most.
  'console-password-verified': ['Console password verified', '控制台密码验证成功'],
  'console-password-failure': ['Wrong console password', '控制台密码错误'],
  'console-password-enabled': ['Console entry password switched on', '已开启进入控制台时验证密码'],
  'console-password-disabled': ['Console entry password switched off', '已关闭进入控制台时验证密码'],
  'email-2fa-enabled': ['Email verification at sign-in switched on', '已开启邮箱二次登录验证'],
  'email-2fa-disabled': ['Email verification at sign-in switched off', '已关闭邮箱二次登录验证'],
  'totp-enabled': ['Authenticator switched on', '已开启身份验证器'],
  'totp-disabled': ['Authenticator switched off', '已关闭身份验证器'],
  'totp-replaced': ['Authenticator replaced', '已更换身份验证器'],
  'ip-whitelist-enabled': ['IP whitelist switched on', '已开启 IP 白名单'],
  'ip-whitelist-disabled': ['IP whitelist switched off', '已关闭 IP 白名单'],
  // v0.16.3: a stricter policy and the browsers already signed in.
  'sessions-ended': ['Sessions that no longer met the policy were ended', '已结束不符合新策略的登录会话'],
  'session-end-failed': ['Some sessions could not be ended yet', '部分登录会话暂未能结束'],
  'ip-whitelist-changed': ['IP whitelist changed', '已修改 IP 白名单'],
  'captcha-disabled': ['Every CAPTCHA switched off', '已关闭全部验证码'],
  'captcha-provider-removed': ['A required CAPTCHA removed', '已移除一项必需验证码'],
  'captcha-host-recovery': ['Sign-in CAPTCHA replaced in the host terminal', '已在宿主终端更换登录验证码'],
  // v0.16.1: one provider switched in the host terminal (settings/captcha-change.js).
  'captcha-host-enabled': ['CAPTCHA switched on in the host terminal', '已在宿主终端启用验证码'],
  'captcha-host-disabled': ['CAPTCHA switched off in the host terminal', '已在宿主终端停用验证码'],
  'captcha-host-temporary': ['CAPTCHA switched off for a limited time in the host terminal', '已在宿主终端临时停用验证码'],
  'captcha-host-restored': ['Host terminal: CAPTCHAs as before the change', '已在宿主终端恢复更改前的验证码'],
  'captcha-host-undone': ['Host terminal: a CAPTCHA change did not work and was undone', '宿主终端的验证码更改未生效，已撤销'],
  'captcha-temporary-expired': ['The temporary CAPTCHA change ended', '临时验证码更改已到期恢复'],
  'captcha-temporary-partial': ['A provider without its credentials was not switched on again', '有平台因凭据已移除而未恢复'],
  // Sign-in.
  'login-success': ['Signed in', '登录成功'],
  'login-whitelist-success': ['Signed in from a whitelisted address', '白名单地址登录成功'],
  'login-failure': ['Sign-in failed', '登录失败'],
  'login-ip-ban': ['An address banned after failed sign-ins', '登录失败过多，已封禁来源地址'],
  'login-global-pause': ['Sign-in paused for everyone after failures', '登录失败过多，已暂停全部登录'],
  'logout': ['Signed out', '已退出登录'],
  'recovery-use': ['Recovery code used', '已使用恢复码'],
  'rate-limit-engaged': ['Rate limiting took effect', '限流已生效'],
  'resource-overload': ['Requests refused because the server is overloaded', '服务器过载，已拒绝部分请求'],
  // Changes and views in this console.
  'settings-save': ['Settings saved', '已保存设置'],
  'settings-restore': ['Previous settings restored', '已恢复上一版设置'],
  'recovery-generate': ['Recovery codes generated', '已生成恢复码'],
  'smtp-test-start': ['Test email started', '已开始发送测试邮件'],
  'smtp-test-success': ['Test email sent', '测试邮件发送成功'],
  'smtp-test-failure': ['Test email failed', '测试邮件发送失败'],
  'provider-secret-reveal': ['CAPTCHA key shown', '已查看验证码密钥'],
  'deployment-field-reveal': ['Deployment value shown', '已查看部署信息'],
  'credential-field-reveal': ['Credential shown', '已查看凭据'],
  'email-enrollment-send': ['Email binding code sent', '已发送邮箱绑定验证码'],
  'email-enrollment-verified': ['Email address verified', '邮箱绑定验证成功']
}
const providers = {
  'tianai': ['Tianai', '天爱'],
  'image': ['Character image', '字符图形'],
  'slider': ['Slider', '滑块'],
  'altcha': ['ALTCHA', 'ALTCHA'],
  'turnstile': ['Cloudflare Turnstile', 'Cloudflare Turnstile'],
  'hcaptcha': ['hCaptcha', 'hCaptcha'],
  'recaptcha': ['Google reCAPTCHA', 'Google reCAPTCHA'],
  'tencent': ['Tencent Cloud CAPTCHA', '腾讯云验证码'],
  'geetest': ['GeeTest', '极验'],
  'renderer:native': ['Fallback renderer (native)', '备用渲染器（原生）'],
  'renderer:js': ['Fallback renderer (pure JavaScript)', '备用渲染器（纯 JavaScript）']
}
export function eventLabel(event, t) {
  const [name, ...rest] = String(event).split(':')
  const provider = rest.join(':')
  const label = eventLabels[name]
  if (!label) return event
  return t(...label) + (provider ? ' · ' + t(...(providers[provider] || [provider, provider])) : '')
}
