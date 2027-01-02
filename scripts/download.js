// One large file from a server that may be slow, far away or briefly broken.
//
// Node's fetch is not used for this. Its HTTP client (undici) ended the whole
// process with an internal assertion when a connection closed while the file was
// still being written: CVE-2026-141997, in undici 7.26.0 to 7.30.3 and so in the
// Node.js releases that contain them (24.22.3 has 7.30.2); fixed in 7.30.4, which
// Node.js 24.24.0 has. Node's own https module is a different client, and the
// administrator's Node.js is never replaced from here.
//
// What is over sooner or later: every attempt ends when nothing arrives for
// stallMs, all of them together at deadlineMs. Only what may pass by itself is
// tried again: no or a broken connection, a timeout, HTTP 408, 429 and 5xx, an
// incomplete file, which is continued where it ended. A file that is complete
// and not the expected one, a refused certificate, any other HTTP status and an
// error of this disk end it at once. TLS and the checksum are never relaxed.
import { createHash } from 'node:crypto'
import { open } from 'node:fs/promises'
import https from 'node:https'
import { setTimeout as sleep } from 'node:timers/promises'

// kind: 'network', 'timeout', 'incomplete', 'http' (status), 'certificate',
// 'redirect', 'too-large' or 'checksum'.
export class DownloadError extends Error {
  constructor(kind, { status, cause, transient = false } = {}) {
    super('Download failed: ' + kind + (status ? ' ' + status : ''), { cause })
    Object.assign(this, { kind, status, transient })
  }
}
const certificate = /^(?:CERT_|ERR_TLS_|ERR_SSL_|UNABLE_TO_|DEPTH_ZERO_|SELF_SIGNED_|HOSTNAME_MISMATCH)/
// An error of a connection, not of a file (writes are marked as such).
function networkError(error) {
  if (error instanceof DownloadError || error?.fromDisk) return error
  if (certificate.test(error?.code || '')) return new DownloadError('certificate', { cause: error })
  return new DownloadError('network', { cause: error, transient: true })
}

// Follows redirects, HTTPS only. Resolves to the response whose body is the file.
async function respond(url, { headers, signal, stallMs, request, redirects = 5 }) {
  if (new URL(url).protocol !== 'https:') throw new DownloadError('redirect')
  const response = await new Promise((resolve, reject) => {
    const call = request(url, { headers, signal }, resolve)
    call.setTimeout(stallMs, () => call.destroy(new DownloadError('timeout', { transient: true })))
    call.on('error', reject)
    call.end()
  })
  const { statusCode: status, headers: { location } } = response
  if (![301, 302, 303, 307, 308].includes(status)) return response
  response.resume()
  if (!location || !redirects) throw new DownloadError('redirect')
  return respond(new URL(location, url).href, { headers, signal, stallMs, request, redirects: redirects - 1 })
}

/**
 * Writes url to file (which must not exist) and returns its size. Throws a
 * DownloadError, or the error of the file system as it is. onRetry(error,
 * seconds) is told before each further attempt.
 */
export async function download({ url, file, sha256, maxBytes, attempts = 5, stallMs = 30_000, deadlineMs = 600_000, request = https.request, pause = sleep, now = Date.now, onRetry = () => {} }) {
  const end = now() + deadlineMs
  const output = await open(file, 'wx', 0o600)
  let size = 0
  let digest = createHash('sha256')
  // What is already here belongs to this version of the file.
  let tag = null
  const disk = async (work) => {
    try {
      return await work
    } catch (error) { throw Object.assign(error, { fromDisk: true }) }
  }
  const restart = async () => {
    await disk(output.truncate(0))
    size = 0
    digest = createHash('sha256')
  }

  async function attempt(signal) {
    const response = await respond(url, { signal, stallMs, request, headers: { 'User-Agent': 'electerm-web-captcha-plus', 'Accept-Encoding': 'identity', ...(size && tag ? { 'Range': 'bytes=' + size + '-', 'If-Range': tag } : {}) } })
    const { statusCode: status, headers } = response
    const goesOn = status === 206 && headers['content-range']?.startsWith('bytes ' + size + '-')
    if (!goesOn && status !== 200) {
      response.resume()
      const wait = Number(headers['retry-after'])
      throw Object.assign(new DownloadError('http', { status, transient: [206, 408, 416, 429].includes(status) || status >= 500 }), { wait: wait > 0 ? wait * 1000 : 0, restart: [206, 416].includes(status) })
    }
    if (!goesOn && size) await restart()
    // Only a strong tag names exactly these bytes.
    tag = /^"/.test(headers.etag || '') ? headers.etag : null
    const expected = headers['content-length'] === undefined ? null : size + Number(headers['content-length'])
    if (expected > maxBytes) {
      response.destroy()
      throw new DownloadError('too-large')
    }
    for await (const chunk of response) {
      if (size + chunk.length > maxBytes) throw new DownloadError('too-large')
      for (let at = 0; at < chunk.length;) at += (await disk(output.write(chunk, at, chunk.length - at, size + at))).bytesWritten
      digest.update(chunk)
      size += chunk.length
    }
    if (!response.complete || (expected !== null && size !== expected)) throw new DownloadError('incomplete', { transient: true })
  }

  try {
    for (let n = 1; ; n++) {
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), Math.max(1, end - now()))
      let error
      try {
        await attempt(controller.signal)
        break
      } catch (caught) {
        // Ended here because the time is up, whatever it looks like.
        error = controller.signal.aborted ? new DownloadError('timeout') : networkError(caught)
      } finally { clearTimeout(timer) }
      if (!error.transient) throw error
      const wait = Math.max(error.wait || 0, Math.min(30_000, 2000 * 2 ** (n - 1)))
      if (n >= attempts || now() + wait >= end) throw error
      if (error.restart) await restart()
      onRetry(error, Math.ceil(wait / 1000))
      await pause(wait)
    }
    if (digest.digest('hex') !== sha256) throw new DownloadError('checksum')
    await disk(output.sync())
    return size
  } finally { await output.close().catch(() => {}) }
}
