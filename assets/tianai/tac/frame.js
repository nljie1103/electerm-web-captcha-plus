// Fixed, local-only child document. No credentials, network API or host session.
let initialized = false
addEventListener('message', event => {
  const config = event.data
  if (initialized || event.source !== parent || event.origin !== location.origin ||
      config?.kind !== 'tianai-init' || !/^[a-f0-9]{32}$/.test(config.nonce || '') ||
      !config.challenge || typeof config.challenge.id !== 'string') return
  initialized = true
  let settled = false
  const send = (kind, proof) => {
    if (settled) return
    if (kind !== 'ready') settled = true
    parent.postMessage({ nonce: config.nonce, kind, proof }, event.origin)
  }
  try {
    const tacConfig = new CaptchaConfig({
      bindEl: '#tac-root',
      requestCaptchaDataUrl: 'unused',
      validCaptchaUrl: 'unused',
      btnRefreshFun: () => send('refresh'),
      btnCloseFun: () => send('cancel')
    })
    tacConfig.requestCaptchaData = () => Promise.resolve({ code: 200, data: config.challenge })
    tacConfig.validCaptcha = (id, track) => {
      if (id !== config.challenge.id || !track || typeof track !== 'object') return send('error')
      send('proof', track)
    }
    const tac = new TAC(tacConfig, { logoUrl: new URL('images/logo.png', location.href).href })
    Promise.resolve(tac.init()).then(() => send('ready'), () => send('error'))
  } catch { send('error') }
})
