// ask-browser.js <action> <domain> [<visitor's address>] [<what is expected>]
// Passes one request to proxy-browser.js and waits for its answer, three
// minutes at most. BROWSER_ADDRESS is where Nginx listens, BROWSER_PASSWORD the
// throwaway host's password.
const { existsSync, readFileSync, renameSync, rmSync, writeFileSync } = require('node:fs')
const [action, domain, visitor = '', expect = ''] = process.argv.slice(2)
const dir = '/browser/'
rmSync(dir + 'answer.json', { force: true })
writeFileSync(dir + 'request.new', JSON.stringify({ action, domain, visitor, expect, address: process.env.BROWSER_ADDRESS, password: process.env.BROWSER_PASSWORD }), { mode: 0o644 })
renameSync(dir + 'request.new', dir + 'request.json')
const end = Date.now() + 180000
const timer = setInterval(() => {
  if (existsSync(dir + 'answer.json')) {
    clearInterval(timer)
    const { ok, done, error, page } = JSON.parse(readFileSync(dir + 'answer.json', 'utf8'))
    if (ok) for (const line of done) console.log('ok     browser: ' + line)
    else console.error('FAIL: browser: ' + error + '\n--- page\n' + page)
    process.exitCode = ok ? 0 : 1
  } else if (Date.now() > end) {
    clearInterval(timer)
    console.error('FAIL: the browser did not answer')
    process.exitCode = 1
  }
}, 250)
