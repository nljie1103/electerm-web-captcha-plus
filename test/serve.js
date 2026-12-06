import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { host } from './host.js'

const { createApp } = await import(pathToFileURL(join(host, 'src/app/server/server.js')))
const app = await createApp()
const server = app.listen(0, '127.0.0.1', () => {
  process.send({ port: server.address().port })
})
