// A setting that is a whole number in a fixed range. It shows what is typed,
// also when that is not valid; saving is then refused here (save-rules.js)
// and by the server.
import React from 'react'
import { Input } from 'antd'
import { securityFields } from '../schema.js'
import { validNumber } from './save-rules.js'

export default function NumberField({ field, label, unit, description, value, disabled, onChange, t }) {
  const { range: [min, max], default: fallback } = securityFields[field]
  const text = String(value ?? '') === '' ? '' : String(value)
  const valid = validNumber(field, text)
  return (
    <div className="plus-security-field">
      <label className="plus-security-label" htmlFor={'plus-' + field}>{label}</label>
      <Input id={'plus-' + field} aria-label={label} type="number" inputMode="numeric" min={min} max={max} step={1} suffix={unit} status={valid ? undefined : 'error'} aria-invalid={!valid} disabled={disabled} value={text} onChange={e => onChange(field, e.target.value)} />
      {description && <span className="plus-security-muted">{description}</span>}
      {!valid && <span className="plus-security-error" role="alert">{t('Enter a whole number from ' + min + ' to ' + max + ' (default ' + fallback + ').', '请输入 ' + min + ' 至 ' + max + ' 之间的整数（默认 ' + fallback + '）。')}</span>}
    </div>
  )
}
