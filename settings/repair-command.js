// The host command shown by the console for one-time proxy repair authorization.
const shellWord = value => /^[A-Za-z0-9._@+/:-]+$/.test(value) ? value : '\'' + value.replace(/'/g, '\'\\\'\'') + '\''

// The one-time host command that authorizes the console's proxy repair, or ''
// when it cannot be written exactly (no HTTPS hostname or unknown version).
// It names no domain: one authorization covers every HTTPS site of this
// deployment (the installer lists them in its plan), so a domain other than
// the one this console was opened on is never left unprotected.
export function authorizeRepairCommand({ host, version, domain }) {
  if (!/^[0-9]+\.[0-9]+\.[0-9]+$/.test(version || '') || !/^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{1,63}$/.test(domain || '')) return ''
  const bootstrap = 'curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v' + version + '/bootstrap.sh | bash -s -- '
  if (host?.mode === 'docker') {
    const target = host.compose ? '--compose-file ' + shellWord(host.compose) + (host.service ? ' --service ' + host.service : '') : '--compose-file /path/to/docker-compose.yaml'
    return bootstrap + 'docker authorize-repair ' + target
  }
  return bootstrap + 'source authorize-repair'
}
