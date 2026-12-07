import { randomBytes, randomInt } from 'node:crypto'
import { createChallenge, verifySolution } from 'altcha-lib'
import { deriveKey } from 'altcha-lib/algorithms/pbkdf2'

export function createAltcha () {
  // Ephemeral keys are appropriate: pending login challenges never survive a restart.
  const hmacSignatureSecret = randomBytes(32).toString('hex')
  const hmacKeySignatureSecret = randomBytes(32).toString('hex')
  const options = { deriveKey, hmacSignatureSecret, hmacKeySignatureSecret }
  return Object.freeze({
    async generate () {
      return createChallenge({
        ...options,
        algorithm: 'PBKDF2/SHA-256',
        cost: 1000,
        counter: randomInt(1000, 3001),
        expiresAt: new Date(Date.now() + 120000)
      })
    },
    async verify (challenge, proof) {
      if (!proof || typeof proof !== 'object' || Array.isArray(proof) ||
        Object.keys(proof).length !== 1 || typeof proof.payload !== 'string' ||
        proof.payload.length > 8192 || !/^[A-Za-z0-9+/=]+$/.test(proof.payload)) return false
      try {
        const payload = JSON.parse(Buffer.from(proof.payload, 'base64').toString('utf8'))
        const solution = payload?.solution
        if (!challenge?.signature || payload?.challenge?.signature !== challenge.signature ||
          !Number.isInteger(solution?.counter) || solution.counter < 0 || solution.counter > 100000 ||
          typeof solution.derivedKey !== 'string' || solution.derivedKey.length !== 64 ||
          /[^a-f0-9]/.test(solution.derivedKey)) return false
        // Always verify against server-held parameters, never client-supplied cost or salt.
        return (await verifySolution({ ...options, challenge, solution: { counter: solution.counter, derivedKey: solution.derivedKey } })).verified === true
      } catch { return false }
    }
  })
}
