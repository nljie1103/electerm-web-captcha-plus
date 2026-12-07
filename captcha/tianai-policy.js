export const tianaiTypes = Object.freeze(['SLIDER', 'ROTATE', 'CONCAT', 'WORD_IMAGE_CLICK', 'POW'])

export function parseTianaiTypes (value = 'SLIDER') {
  if (typeof value !== 'string') throw new TypeError('Invalid Tianai type')
  const types = value.split(',')
  if (new Set(types).size !== types.length || types.some(type => !tianaiTypes.includes(type))) throw new TypeError('Invalid Tianai type')
  return types
}

export function parseTianaiMode (value = 'random') {
  if (!['random', 'all'].includes(value)) throw new TypeError('Invalid Tianai mode')
  return value
}

export function parseMfaMode (value = 'all') {
  if (!['any', 'all'].includes(value)) throw new TypeError('Invalid MFA_MODE')
  return value
}
