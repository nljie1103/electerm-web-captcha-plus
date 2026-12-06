import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// Default to sibling checkouts, as in the installation guide.
export const host = process.env.ELECTERM_WEB_DIR
  ? resolve(process.env.ELECTERM_WEB_DIR)
  : fileURLToPath(new URL('../../electerm-web/', import.meta.url))
