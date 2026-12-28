// node stop-work.mjs <base-url> <file the component writes> <its milliseconds>
// What is going on when somebody stops Electerm Web: signs in as an API client
// (no CAPTCHA configured, SIGN_IN_PASSWORD), starts the component slow-stop
// (lib.sh work_at_stop) and a shell over the page's WebSockets, says "ready"
// and stays until the host is gone.
const [base, file, ms] = process.argv.slice(2)
const answer = await fetch(base + '/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json', 'Origin': base }, body: JSON.stringify({ password: process.env.SIGN_IN_PASSWORD }) })
if (answer.status !== 200) throw new Error('the sign-in answered ' + answer.status)
const cookie = answer.headers.getSetCookie().map(line => line.split(';')[0]).join('; ')
const open = path => new Promise((resolve, reject) => {
  const socket = new WebSocket(base.replace('http', 'ws') + path, { headers: { Cookie: cookie, Origin: base } })
  socket.onopen = () => resolve(socket)
  socket.onerror = () => reject(new Error('no WebSocket for ' + path))
})
const page = await open('/common/s')
const waiting = new Map()
page.onmessage = ({ data }) => {
  const { id, error, data: value } = JSON.parse(data)
  const settle = waiting.get(id)
  if (typeof settle === 'function') settle(error ? Promise.reject(new Error(error.message)) : value)
}
const ask = message => new Promise((resolve) => {
  const id = 'work-' + waiting.size
  waiting.set(id, resolve)
  page.send(JSON.stringify({ id, ...message }))
})
await ask({ action: 'runSync', func: 'runWidget', args: ['slow-stop', { file, ms: Number(ms) }] })
const { pid } = await ask({ action: 'create-terminal', body: { uid: 'work', type: 'local', termType: 'local', term: 'xterm-256color', cols: 80, rows: 24, execLinux: '/bin/sh', execLinuxArgs: [] } })
const shell = await open('/terminals/' + pid)
let shown = ''
shell.binaryType = 'arraybuffer'
shell.onmessage = ({ data }) => {
  shown += typeof data === 'string' ? data : new TextDecoder().decode(data)
  if (!/\b42\b/.test(shown)) return
  shell.onmessage = null
  console.log('ready')
}
shell.onclose = () => process.exit(0)
shell.send('echo $((40+2)); sleep 600\r')
