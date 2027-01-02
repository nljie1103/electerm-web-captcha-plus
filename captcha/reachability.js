// Whether this server can reach the service that checks Tencent's and GeeTest's
// answers, for the health monitor and the console's test.
//
// Neither vendor documents a request that proves a working key without a
// visitor's proof. So this asks the documented verification interface itself
// (not the vendor's home page or another product version) without any key, ID or
// proof: nothing that could be counted or billed as a verification. An answer in
// the interface's documented form means that it is reached and answers; it says
// nothing about the keys, the widget in a browser or the next verification.
// No answer, or HTTP 5xx, is a failure. Everything else proves nothing.
//   GeeTest v4  https://docs.geetest.com/gt4/deploy/server
//   Tencent     https://cloud.tencent.com/document/api/1110/36926
import { probeError, probeHttp, probeSignal } from './errors.js'

export const geetestValidate = 'https://gcaptcha4.geetest.com/validate'
export const tencentHosts = Object.freeze({ cn: 'captcha.tencentcloudapi.com', intl: 'captcha.intl.tencentcloudapi.com' })

const documented = {
  geetest: body => ['error', 'success'].includes(body?.status),
  tencent: body => typeof body?.Response?.RequestId === 'string'
}
const question = {
  geetest: () => [geetestValidate, { body: new URLSearchParams() }],
  tencent: region => ['https://' + tencentHosts[region] + '/', { headers: { 'Content-Type': 'application/json', 'X-TC-Action': 'DescribeCaptchaResult', 'X-TC-Version': '2019-07-22' }, body: '{}' }]
}

/** An adapter's probe: { result: 'reachable' | 'unavailable' | 'rate-limited' | 'inconclusive', code }. */
export const reachability = (provider, request, region) => async ({ signal } = {}) => {
  try {
    const [url, options] = question[provider](region)
    const response = await request(url, { method: 'POST', redirect: 'error', signal: probeSignal(signal), ...options })
    const http = probeHttp(response)
    if (http) return http
    const body = await response.json().catch(() => null)
    return documented[provider](body) ? { result: 'reachable', code: 'answered' } : { result: 'inconclusive', code: response.ok ? 'unexpected-answer' : 'http-' + response.status }
  } catch (e) { return probeError(e) }
}
