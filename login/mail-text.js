// The three messages this extension sends. Plain text, one recipient, fixed
// wording: nothing a visitor or a request supplies appears in them except
// the language, and the only variable parts are the code and its lifetime.
const duration = (seconds, zh) => {
  const whole = seconds % 60 === 0
  const value = whole ? seconds / 60 : seconds
  if (zh) return value + (whole ? ' 分钟' : ' 秒')
  return value + ' ' + (whole ? 'minute' : 'second') + (value === 1 ? '' : 's')
}

const texts = {
  signIn: {
    en: (code, seconds) => ['Electerm Web sign-in code', 'Your sign-in code: ' + code + '. It expires in ' + duration(seconds) + '. If you are not signing in, someone else knows your password: change it.'],
    zh: (code, seconds) => ['Electerm Web 登录验证码', '您的登录验证码：' + code + '。' + duration(seconds, true) + '内有效。如果不是您本人在登录，说明他人已知道您的密码，请尽快修改。']
  },
  binding: {
    en: (code, seconds) => ['Electerm Web CAPTCHA Plus email binding code', 'Your email binding code: ' + code + '. It expires in ' + duration(seconds) + '. If you did not request this, ignore this message.'],
    zh: (code, seconds) => ['Electerm Web CAPTCHA Plus 邮箱绑定验证码', '您的邮箱绑定验证码：' + code + '。' + duration(seconds, true) + '内有效。如非本人操作，请忽略此邮件。']
  },
  test: {
    en: () => ['Electerm Web CAPTCHA Plus email test', 'This is a requested configuration test. No login code is included.'],
    zh: () => ['Electerm Web CAPTCHA Plus 邮件测试', '这是一封由管理员在安全控制台发起的配置测试邮件，不包含登录验证码。']
  }
}

/** 'zh' or 'en' from a fixed value or an Accept-Language header. */
export const mailLanguage = value => /^\s*zh\b/i.test(String(value ?? '')) ? 'zh' : 'en'

/** [subject, text] of a message. */
export const mailText = (kind, lang, code, seconds) => texts[kind][lang === 'zh' ? 'zh' : 'en'](code, seconds)
