// Words for captcha/diagnosis.js and captcha/outcomes.js in the console:
// [English, Chinese]. scripts/manager/captcha_diagnosis.py has the terminal's.
export const factNames = {
  browser: ['Widget in a browser', '浏览器组件'],
  server: ['Vendor reached by this server', '服务器连接平台'],
  interface: ['Verification interface', '核验接口'],
  verified: ['Passed by a person', '真实通过'],
  fallback: ['Fallback', '备用验证']
}
export const factTexts = {
  browser: {
    'answered': ['loaded and answered', '已加载并交回结果', 'green'],
    'no-answer-yet': ['shown, no answer yet', '已下发，尚无结果', 'default'],
    'not-seen': ['not seen', '未观察到', 'default']
  },
  server: {
    'reached': ['reached', '可连接', 'green'],
    'unreachable': ['no answer', '无响应', 'red'],
    'service-error': ['server error', '平台返回服务错误', 'red'],
    'rate-limited': ['rate limited', '被平台限流', 'orange'],
    'unclear': ['unclear answer', '响应无法识别', 'orange'],
    'not-checked': ['not checked', '未探测', 'default']
  },
  interface: {
    'answers': ['answers', '有响应', 'green'],
    'service-error': ['error', '返回服务错误', 'red'],
    'unconfirmed': ['cannot tell', '无法确认', 'default'],
    'not-checked': ['not checked', '未探测', 'default']
  },
  verified: {
    'yes': ['yes', '有', 'green'],
    'not-seen': ['not since the start', '启动以来没有', 'default']
  },
  fallback: {
    'off': ['off', '未开启', 'default'],
    'not-included': ['not included', '未包含此平台', 'default'],
    'no-hostname': ['no: login hostname not set', '不可用：未设置登录域名', 'orange'],
    'waiting': ['ready for an outage', '已就绪，确认故障后启用', 'blue'],
    'active': ['in use', '使用中', 'gold'],
    'no-renderer': ['needed, but no renderer works: sign-in refused', '需要但无可用渲染器，已拒绝登录', 'red']
  }
}
export const adviceTexts = {
  none: ['Nothing to do.', '无需处理。'],
  test: ['No evidence yet: run “Test saved CAPTCHA” once.', '尚无证据：请运行一次“测试已保存的验证码”。'],
  keys: ['The vendor refuses the key, the account or this server: check them, then test.', '平台拒绝了密钥、账号或本服务器：请核对后重新测试。'],
  hostname: ['An answer came from a hostname that is not listed: check the login hostnames here and at the vendor.', '收到来自未列出域名的结果：请核对此处与平台后台的域名设置。'],
  network: ['This server gets no answer: check its outgoing network, DNS and firewall. If nobody can sign in, run “electerm-captcha recover-captcha” on the host.', '本服务器无法得到平台响应：请检查出站网络、DNS 与防火墙。如果无法登录，可在宿主终端运行 electerm-captcha recover-captcha。'],
  vendor: ['The vendor answers with a server error: wait and see its status page. If nobody can sign in, run “electerm-captcha recover-captcha” on the host.', '平台返回服务错误：请稍候并查看平台公告。如果无法登录，可在宿主终端运行 electerm-captcha recover-captcha。'],
  quota: ['The vendor limits the requests: check the quota and the bill.', '平台限制了请求频率：请检查配额与账单。'],
  bypass: ['GeeTest is in its emergency mode and verifies nobody; such answers are refused. Retry later.', '极验处于容灾放行状态，没有真正核验，相关结果一律不予通过。请稍后重试。'],
  browser: ['Shown several times, never answered: open the test window and look at the loading error.', '多次下发但没有浏览器交回结果：请打开测试窗口查看加载错误。'],
  retry: ['It answered, but nobody passed yet: try again or run a test.', '平台有响应，但尚无人通过：请重试或运行测试。']
}
export const outcomeTexts = {
  'verified': ['passed', '通过'],
  'refused': ['not passed', '未通过'],
  'expired': ['expired or used', '过期或重复使用'],
  'hostname': ['hostname not allowed', '域名不符'],
  'config': ['settings refused', '配置被拒绝'],
  'rate-limited': ['rate limited', '被限流'],
  'bypass': ['emergency mode, not verified', '容灾放行，未核验'],
  'service-error': ['server error', '服务错误'],
  'unexpected': ['unclear answer', '响应无法识别'],
  'timeout': ['timeout', '超时'],
  'network': ['no connection', '无法连接'],
  'browser-ticket': ['given up by the browser', '浏览器端放弃']
}
// What no check of this server can see; said wherever fallback is chosen.
export const blindSpots = ['Not noticed automatically: a widget that fails only in browsers, and a verification that fails while the vendor\'s server still answers. The original CAPTCHA then stays required.', '无法自动发现：仅浏览器端加载失败，或平台服务器仍有响应但核验本身异常。此时仍要求完成原验证码。']
