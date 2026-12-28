// SIMULATED widgets of the five commercial CAPTCHA vendors for the browser of
// the vendor-login scenarios (vendor-browser.js). They follow the vendors'
// documented browser interfaces. Instead of a challenge each shows three
// buttons, which say what is to become of it: an answer the vendor accepts,
// one it refuses, and one that is too old. vendor-server.js reads that from
// the token. No challenge of a genuine vendor is solved or avoided by this.
const common = `
  const draw = (vendor, root, deliver, extra = {}) => {
    const box = document.createElement('div')
    box.style.cssText = 'width:300px;height:60px'
    box.dataset.simulated = vendor
    for (const outcome of ['right', 'wrong', 'stale']) {
      const button = document.createElement('button')
      button.type = 'button'
      // The sign-in page sets no text size there: a genuine widget brings its own.
      button.style.cssText = 'font:13px/20px sans-serif;height:24px'
      button.textContent = vendor + ' ' + outcome
      button.onclick = () => {
        for (const other of box.children) other.disabled = true
        const made = { vendor, outcome, hostname: location.hostname, id: crypto.randomUUID(), ...extra }
        deliver(btoa(JSON.stringify(made)).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', ''))
      }
      box.append(button)
    }
    root.append(box)
    return () => box.remove()
  }
  const checkbox = (vendor, extra = () => ({})) => {
    const drawn = []
    return {
      render(root, options) {
        const show = () => draw(vendor, root, token => options.callback(token), extra(options))
        const widget = { off: show(), again() { this.off(); this.off = show() } }
        return drawn.push(widget)
      },
      remove: id => drawn[id - 1]?.off(),
      reset: id => drawn[id - 1]?.again()
    }
  }
`
const script = body => '(() => {' + common + body + '})()'

export const widgets = {
  'challenges.cloudflare.com': script('window.turnstile=checkbox("turnstile",o=>({action:o.action,cdata:o.cData}));window.plusNativeReady_turnstile?.()'),
  'js.hcaptcha.com': script('window.hcaptcha=checkbox("hcaptcha");window.plusNativeReady_hcaptcha?.()'),
  'www.google.com': script('const g=checkbox("recaptcha");delete g.remove;window.grecaptcha={enterprise:g};window.plusNativeReady_recaptcha?.()'),
  'turing.captcha.qcloud.com': script(`window.TencentCaptcha=function(root,id,done){
    let off
    this.show=()=>{off=draw("tencent",root,ticket=>done({ret:0,ticket,randstr:"@sim"}))}
    this.destroy=()=>off?.()
  }`),
  'static.geetest.com': script(`window.initGeetest4=(options,callback)=>{
    const on={}
    let off,token
    callback({
      isOffline:()=>false,onError(){},onReady(f){on.ready=f},onSuccess(f){on.success=f},
      getValidate:()=>({lot_number:token,captcha_output:"o",pass_token:"p",gen_time:"1"}),
      appendTo(root){off=draw("geetest",root,t=>{token=t;on.success()});on.ready()},
      destroy(){off?.()}
    })
  }`)
}
