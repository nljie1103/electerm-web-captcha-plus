// Tests of other behaviour (CAPTCHA flows, MFA, the login guard) make many
// requests a second from one address. They run with rate limiting turned
// off, which is a supported setting: per-client limits are off and every
// global, provider and concurrency limit is at its mandatory ceiling
// (limits/policy.js). The limits themselves are tested in limits-*.test.js
// and challenge-limit.test.js with the default policy.
export const functionalLimits = Object.freeze({ RATE_LIMIT_ENABLED: '0', RL_ACCOUNT_PROTECTION: '0' })
