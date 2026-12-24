let host
export function setHost(value) {
  host = value
}
export default {
  createElement: (...args) => host.React.createElement(...args),
  get Fragment() { return host.React.Fragment }
}
export const useEffect = (...args) => host.React.useEffect(...args)
export const useLayoutEffect = (...args) => host.React.useLayoutEffect(...args)
export const useRef = (...args) => host.React.useRef(...args)
export const useState = (...args) => host.React.useState(...args)
export const useMemo = (...args) => host.React.useMemo(...args)
export function Button(props) {
  return host.React.createElement(host.Button, props)
}
export function Input(props) {
  return host.React.createElement(host.Input, props)
}
export function Spin() {
  return host.React.createElement('span', { role: 'status' }, '…')
}
// A built file of the login page (login/client-files.js).
export function assetUrl(file) {
  return host.url('/api/login/client/' + file)
}
// Official 6.3.6 extension supplies React, Button and Input only.
export const Typography = { Text: ({ type, children, ...props }) => host.React.createElement('span', { ...props, style: { color: type === 'danger' ? 'var(--error)' : type === 'secondary' ? 'var(--text-light)' : undefined } }, children) }
export function Radio({ children }) {
  return host.React.createElement('label', null, children)
}
Radio.Group = ({ value, disabled, onChange, children }) => host.React.createElement('div', { role: 'radiogroup', style: { display: 'flex', justifyContent: 'center', gap: 12 } }, host.React.Children.map(children, child => host.React.createElement('label', { key: child.props.value }, host.React.createElement('input', { type: 'radio', name: 'plus-mfa-method', value: child.props.value, checked: value === child.props.value, disabled, onChange }), child.props.children)))
