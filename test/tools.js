// Test-only packages live in tools/test/ with their own lockfile, so host
// installations never download them: npm ci --prefix tools/test.
import { createRequire } from 'node:module'

export const requireTool = createRequire(new URL('../tools/test/package.json', import.meta.url))
