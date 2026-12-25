// One line for the administrator who runs the installer, in the language that
// was chosen there (CAPTCHA_PLUS_LANG); English otherwise.
export const say = (en, zh) => console.log(process.env.CAPTCHA_PLUS_LANG === 'zh' ? zh : en)
