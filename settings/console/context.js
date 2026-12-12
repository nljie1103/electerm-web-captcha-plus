// State and actions of the security console, shared by its sections.
// SecuritySettings (settings/native-security.jsx) owns all state; sections
// only read it and call the actions it provides.
import { createContext, useContext } from 'react'

export const ConsoleContext = createContext(null)

export function useConsole() {
  const value = useContext(ConsoleContext)
  if (!value) throw new Error('useConsole requires ConsoleContext')
  return value
}
