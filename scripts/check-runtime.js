// Exit 0 when the Tianai runtime is ready to use as installed: the JAR matches
// runtime/SHA256SUMS and the bundled Java runs and matches its manifest (or,
// with TIANAI_ALLOW_SYSTEM_JAVA=1, a system Java 21+ runs). 1: run
// `npm run setup`. 2: the JAR or its checksum is missing or damaged; only the
// release of the extension itself puts that right.
import { bundledJava, createRuntimeVerifier, diagnoseCommand, findJava, serviceIntact } from '../runtime/java.js'
if (!(await serviceIntact())) process.exit(2)
if (diagnoseCommand(bundledJava).ok && (await createRuntimeVerifier()()).ok) process.exit(0)
process.exit(process.env.TIANAI_ALLOW_SYSTEM_JAVA === '1' && findJava() ? 0 : 1)
