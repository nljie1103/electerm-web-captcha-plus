// The console's reverse proxy status, from the request's IP diagnosis and the
// host agent's last report (see docs/install.md, "Reverse proxy repair").
//   not-configured          no trusted IP source, and nothing needs one
//   configuration-required  a local proxy is in front, or the whitelist needs a source
//   configured-unverified   proxy trust is set, but this request did not come through it
//   degraded                the trusted proxy no longer sends its private proof
//   verified                this request's client address is verified
//   repair-failed           the last repair failed (host-job.js says how it ended)
export function proxyRepairState({ ipStatus, agent, whitelistEnabled = false }) {
  if (agent?.operation === 'repair-ip' && agent.state === 'failed') return 'repair-failed'
  if (ipStatus?.currentIp) return 'verified'
  const source = ipStatus?.source || 'disabled'
  const reason = ipStatus?.reason
  if (source === 'trusted-proxy') return reason === 'proxy-proof-missing' || reason === 'proxy-proof-required' ? 'degraded' : 'configured-unverified'
  if (reason === 'local-proxy-peer' || reason === 'unexpected-forwarding' || whitelistEnabled) return 'configuration-required'
  return 'not-configured'
}
