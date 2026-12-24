// Whose address a resolved visitor address is, for the console: a CDN's or a
// private one means the visitors' own addresses are not being restored.
import { BlockList, isIP } from 'node:net'

// Cloudflare's published ranges (https://www.cloudflare.com/ips/), the same
// list as scripts/proxy_config.py (checked by test/ip-whitelist.test.js).
export const cloudflareRanges = Object.freeze([
  '173.245.48.0/20',
  '103.21.244.0/22',
  '103.22.200.0/22',
  '103.31.4.0/22',
  '141.101.64.0/18',
  '108.162.192.0/18',
  '190.93.240.0/20',
  '188.114.96.0/20',
  '197.234.240.0/22',
  '198.41.128.0/17',
  '162.158.0.0/15',
  '104.16.0.0/13',
  '104.24.0.0/14',
  '172.64.0.0/13',
  '131.0.72.0/22',
  '2400:cb00::/32',
  '2606:4700::/32',
  '2803:f800::/32',
  '2405:b500::/32',
  '2405:8100::/32',
  '2a06:98c0::/29',
  '2c0f:f248::/32'
])
const privateRanges = ['127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10', '169.254.0.0/16', '::1/128', 'fc00::/7', 'fe80::/10']
const listOf = (ranges) => {
  const list = new BlockList()
  for (const range of ranges) {
    const [address, prefix] = range.split('/')
    list.addSubnet(address, Number(prefix), isIP(address) === 6 ? 'ipv6' : 'ipv4')
  }
  return list
}
const cloudflare = listOf(cloudflareRanges)
const local = listOf(privateRanges)

/** 'cloudflare', 'private', 'public', or null without an address. */
export function addressKind(ip) {
  const family = isIP(ip || '')
  if (!family) return null
  const type = family === 6 ? 'ipv6' : 'ipv4'
  return cloudflare.check(ip, type) ? 'cloudflare' : local.check(ip, type) ? 'private' : 'public'
}
