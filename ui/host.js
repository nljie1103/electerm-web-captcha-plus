let host
export function setHost (value) { host = value }
export default {
  createElement: (...args) => host.React.createElement(...args),
  get Fragment () { return host.React.Fragment }
}
export const useEffect = (...args) => host.React.useEffect(...args)
export const useRef = (...args) => host.React.useRef(...args)
export const useState = (...args) => host.React.useState(...args)
export const useMemo = (...args) => host.React.useMemo(...args)
export function Button (props) { return host.React.createElement(host.Button, props) }
export function Input (props) { return host.React.createElement(host.Input, props) }
export function Spin () { return host.React.createElement('span', { role: 'status' }, '…') }
export function assetUrl (path) { return host.url('/api/login/captcha-assets/' + path) }
