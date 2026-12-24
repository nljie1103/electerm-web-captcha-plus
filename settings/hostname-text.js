// What the console says about login hostnames ([English, Chinese]). Pure data
// for the browser; the rules are in captcha/hostnames.js.
export const hostnameAdminText = [
  'The hostname in use is not among those authorized for the commercial CAPTCHA. This is a hostname setting, not an outage of the CAPTCHA service, so no fallback CAPTCHA is used.',
  '当前访问域名与商业验证码平台授权域名不匹配。这属于域名配置问题，并非验证码平台服务故障，系统不会自动切换为备用验证码。'
]
export const canonicalText = [
  'Use one HTTPS login domain per deployment. The CAPTCHA allowlists, cookies, origin checks, certificates and proxy settings then all refer to the same name. Several domains keep working, but each one must be allowed by every commercial CAPTCHA you enable.',
  '建议每个部署只使用一个 HTTPS 登录域名：验证码平台的域名授权、Cookie、来源校验、证书和反向代理都只对应同一个名称。多个域名仍可使用，但每个域名都必须获得所有已启用商业验证码平台的授权。'
]
// Where the vendor keeps its own list; this console cannot read it.
export const vendorListText = {
  turnstile: ['Cloudflare dashboard > Turnstile > widget > Hostname Management. A listed name covers its subdomains.', 'Cloudflare 控制台 → Turnstile → 对应组件 → Hostname Management；填写的域名包含其子域名。'],
  recaptcha: ['Google Cloud console > reCAPTCHA > key > Domains. A listed domain covers its subdomains.', 'Google Cloud 控制台 → reCAPTCHA → 对应密钥 → 域名列表；填写的域名包含其子域名。'],
  hcaptcha: ['hCaptcha dashboard > site > allowed domains.', 'hCaptcha 控制台 → 站点设置中的允许域名。'],
  tencent: ['Tencent Cloud CAPTCHA console > the application\'s domain settings.', '腾讯云验证码控制台 → 对应应用的域名设置。'],
  geetest: ['GeeTest console > the CAPTCHA ID\'s settings.', '极验后台 → 对应验证 ID 的设置。']
}
export const states = {
  expected: ['Listed', '已列出'],
  unauthorized: ['Not listed', '未列出'],
  unknown: ['Cannot be decided', '无法判断']
}
export const sources = {
  'setting': ['login hostnames setting', '登录域名设置'],
  'public-origin': ['PUBLIC_ORIGIN', 'PUBLIC_ORIGIN']
}
