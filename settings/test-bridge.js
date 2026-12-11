// Only the isolated test iframe can request these fixed verification operations.
export function testAction(body, challenge) {
  if (!body || typeof body !== 'object' || Array.isArray(body) || !['verify', 'retry', 'finish'].includes(body.action)) return null
  if (body.captchaId !== challenge.id) return null
  const out = { action: body.action, captchaId: challenge.id, revision: challenge.revision, requestId: challenge.requestId }
  if (body.action === 'verify') {
    if (typeof body.part !== 'string' || body.part.length > 64 || typeof body.partId !== 'string' || body.partId.length > 128) return null
    out.part = body.part
    out.partId = body.partId
    out.proof = body.proof
    if (body.waiting === true)out.waiting = true
  } else if (body.action === 'retry') {
    if (typeof body.retryPart !== 'string' || body.retryPart.length > 64) return null
    out.retryPart = body.retryPart
  } else {
    if (typeof body.captchaReceipt !== 'string' || !/^[a-f0-9]{64}$/.test(body.captchaReceipt)) return null
    out.captchaReceipt = body.captchaReceipt
  }
  try {
    if (JSON.stringify(out).length > 32768) return null
  } catch { return null }
  return out
}
