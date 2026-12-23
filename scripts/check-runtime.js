// Exit 0 when the Tianai runtime is ready to use as installed: the JAR matches
// runtime/SHA256SUMS and the bundled Java runs and matches its manifest (or,
// with TIANAI_ALLOW_SYSTEM_JAVA=1, a system Java 21+ runs). 1: run
// `npm run setup`. 2: the JAR itself is damaged.
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { bundledJava, createRuntimeVerifier, diagnoseCommand, findJava, jar } from '../runtime/java.js'
const expected = (await readFile(new URL('../runtime/SHA256SUMS', import.meta.url), 'utf8')).split(/\s+/)[0]
if (createHash('sha256').update(await readFile(jar)).digest('hex') !== expected) process.exit(2)
if (diagnoseCommand(bundledJava).ok && (await createRuntimeVerifier()()).ok) process.exit(0)
process.exit(process.env.TIANAI_ALLOW_SYSTEM_JAVA === '1' && findJava() ? 0 : 1)
