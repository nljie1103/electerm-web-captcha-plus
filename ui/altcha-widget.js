// ALTCHA's widget is by far the largest part of the login page, so it is a
// file of its own (client/altcha-*.js), loaded only for a challenge that has
// an ALTCHA part.
import { sdkDeadlineMs } from './sdk-loader.js'

const load = async (lang) => {
  await import('altcha')
  if (lang === 'zh') await import('altcha/i18n/zh-cn')
}

export function loadAltcha(lang) {
  let timer
  const deadline = new Promise((_resolve, reject) => {
    timer = setTimeout(() => reject(new Error('sdk-timeout')), sdkDeadlineMs)
  })
  return Promise.race([load(lang), deadline]).finally(() => clearTimeout(timer))
}
