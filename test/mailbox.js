import { execFileSync } from 'node:child_process'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { requireTool } from './tools.js'

const { SMTPServer } = requireTool('smtp-server')

export async function openMailbox(dir, { allowTest = false } = {}) {
  const key = join(dir, 'smtp.key')
  const cert = join(dir, 'smtp.pem')
  execFileSync('openssl', [
    'req',
    '-x509',
    '-newkey',
    'rsa:2048',
    '-nodes',
    '-days',
    '1',
    '-subj',
    '/CN=localhost',
    '-addext',
    'subjectAltName=IP:127.0.0.1,DNS:localhost',
    '-keyout',
    key,
    '-out',
    cert
  ], { stdio: 'ignore' })
  const inbox = {}
  const server = new SMTPServer({
    key: await readFile(key),
    cert: await readFile(cert),
    disabledCommands: ['AUTH'],
    onData(stream, session, done) {
      let message = ''
      stream.setEncoding('utf8')
      stream.on('data', (chunk) => {
        message += chunk
      })
      stream.on('error', done)
      stream.on('end', () => {
        const match = message.match(/Your sign-in code: (\d{6})/)
        if (session.secure && allowTest && message.includes('This is a requested configuration test. No login code is included.')) {
          inbox.testReceived = true
          return done()
        }
        const binding = message.match(/Your email binding code: (\d{6})/)
        if (session.secure && binding) {
          inbox.binding = binding[1]
          return done()
        }
        if (!session.secure || !match) return done(new Error('Expected email code over TLS'))
        inbox.code = match[1]
        inbox.recipient = session.envelope.rcptTo[0].address
        done()
      })
    }
  })
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  return { cert, port: server.server.address().port, inbox, close: () => new Promise(resolve => server.close(resolve)) }
}
