// The way back into the security console after signing in again: the console
// links to the sign-in page with this fragment, and the sign-in form then
// opens the console instead of the workspace. One fixed word, so a link can
// lead nowhere else, and nothing about the console's state is in it.
export const returnHash = '#captcha-settings'
export const returnPath = (hash, url) => hash === returnHash ? url('/captcha-settings/') : null
