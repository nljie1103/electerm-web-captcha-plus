import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { findJava, jar } from '../runtime/java.js'
const expected = (await readFile(new URL('../runtime/SHA256SUMS', import.meta.url), 'utf8')).split(/\s+/)[0]
if (createHash('sha256').update(await readFile(jar)).digest('hex') !== expected)process.exit(2)
process.exit(findJava() ? 0 : 1)
