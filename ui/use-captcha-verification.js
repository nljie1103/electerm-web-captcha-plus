// React's view of a challenge's controller (captcha-controller.js): a new
// controller for every challenge ID, its state for rendering, and the
// visitor's answers handed to it. The controller and the server decide
// everything else.
import { createCaptchaController, maxVerifying } from './captcha-controller.js'
import { answerKey, captchaParts, partComplete } from './captcha-parts.js'
import { useEffect, useLayoutEffect, useRef, useState } from './host.js'
import { postJson } from './request.js'

const none = { verified: [], pending: [], retrying: [], failedParts: [], partErrors: {}, replacements: {}, parts: {}, failed: false, receipt: null, expires: 0, retryAt: 0 }

// onLost: the server no longer knows the challenge; the caller gets another.
export default function useCaptchaVerification(challenge, answers, setAnswers, onLost, url, request) {
  const id = challenge?.type && challenge.type !== 'none' ? challenge.id : undefined
  const [progress, setProgress] = useState({ id: null })
  const controller = useRef(null)
  const callbacks = useRef({})
  callbacks.current = { onLost, setAnswers }

  // Before the challenge is painted, so its first click already counts.
  useLayoutEffect(() => {
    if (!id) {
      controller.current = null
      setProgress({ id: null })
      return undefined
    }
    const abort = new AbortController()
    const current = createCaptchaController({
      challenge,
      post: (body, timeoutMs) => postJson(url('/api/login/challenge'), body, { timeoutMs, request, signal: abort.signal }),
      onChange: setProgress,
      onLost: () => callbacks.current.onLost?.(),
      clearAnswer: key => callbacks.current.setAnswers((previous) => {
        if (!Object.hasOwn(previous, key)) return previous
        const next = { ...previous }
        delete next[key]
        return next
      }),
      visible: () => document.visibilityState !== 'hidden'
    })
    controller.current = current
    setProgress(current.snapshot())
    // Timers stop in a suspended page. It looks at the clock when it is back.
    const wake = () => document.visibilityState !== 'hidden' && current.wake()
    const events = [[document, 'visibilitychange'], [window, 'pageshow'], [window, 'focus'], [window, 'online']]
    for (const [target, name] of events) target.addEventListener(name, wake)
    return () => {
      // A replaced or closed form takes its requests and timers with it.
      for (const [target, name] of events) target.removeEventListener(name, wake)
      current.dispose()
      abort.abort()
    }
  }, [id])

  useEffect(() => {
    if (!id || progress.id !== id || progress.receipt || progress.failed) return
    let verifying = progress.pending.length
    for (const original of captchaParts(challenge)) {
      if (verifying >= maxVerifying) return
      const key = answerKey(original)
      const part = progress.replacements[key] || original
      if (!['ready', 'initializing'].includes(progress.parts[key]?.phase)) continue
      if (part.type === 'image' ? typeof answers[key] === 'string' && answers[key].length > 0 : partComplete(part, answers)) {
        verifying++
        controller.current?.verify(key, answers[key])
      }
    }
  }, [challenge, answers, progress])

  if (!id || progress.id !== id) return none
  const { retry, loaded, ready, fail, refused } = controller.current
  return { ...progress, retryPart: retry, partLoaded: loaded, partReady: ready, markPartFailed: fail, refused }
}
