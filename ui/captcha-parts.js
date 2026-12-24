// What a challenge from the server contains, shared by the login form, the
// verification state (use-captcha-verification.js) and the widgets.
export function captchaParts(challenge) {
  if (!challenge || challenge.type === 'none') return []
  return challenge.type === 'multiple' ? challenge.challenges : [challenge]
}

export const answerKey = part => part.answerKey || part.type

export function partComplete(part, answers) {
  if (part.type === 'slider') return Number.isInteger(answers.slider) && answers.slider >= 0 && answers.slider <= part.width - part.pieceWidth
  if (part.type === 'image') return typeof answers[answerKey(part)] === 'string' && /^[A-HJ-NP-Z2-9]{5}$/i.test(answers[answerKey(part)])
  return Object.hasOwn(answers, answerKey(part)) && !!answers[answerKey(part)] && typeof answers[answerKey(part)] === 'object'
}
