import React, { useRef } from './host.js'
export default function Slider({ part, value, setValue, lang, disabled }) {
  const frame = useRef(null)
  const drag = useRef(null)
  const max = part.width - part.pieceWidth
  const position = Number.isInteger(value) ? value : 0
  const clamp = n => Math.max(0, Math.min(max, Math.round(n)))
  function move(e) {
    if (disabled || drag.current?.id !== e.pointerId) return
    const rect = frame.current.getBoundingClientRect()
    setValue(clamp((e.clientX - rect.left) * part.width / rect.width - drag.current.offset))
  }
  function start(e) {
    if (disabled || e.button !== 0) return
    const rect = frame.current.getBoundingClientRect()
    drag.current = { id: e.pointerId, offset: (e.clientX - rect.left) * part.width / rect.width - position }
    e.currentTarget.setPointerCapture(e.pointerId)
    e.preventDefault()
  }
  function end(e) {
    if (drag.current?.id !== e.pointerId) return
    move(e)
    drag.current = null
    if (e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId)
  }
  return (
    <div style={{ width: '100%', maxWidth: part.width, minWidth: 0 }}>
      <div ref={frame} style={{ position: 'relative', width: '100%', aspectRatio: part.width + '/' + part.height, overflow: 'hidden', lineHeight: 0 }}>
        <img src={part.image} alt="" draggable={false} style={{ width: '100%', height: '100%', display: 'block', objectFit: 'fill', pointerEvents: 'none' }} />
        <img data-testid="slider-piece" src={part.piece} alt="" draggable={false} onPointerDown={start} onPointerMove={move} onPointerUp={end} onPointerCancel={() => { drag.current = null }} style={{ position: 'absolute', left: (100 * position / part.width) + '%', top: (100 * part.top / part.height) + '%', width: (100 * part.pieceWidth / part.width) + '%', height: (100 * part.pieceHeight / part.height) + '%', maxWidth: 'none', maxHeight: 'none', touchAction: 'none', cursor: disabled ? 'default' : 'grab', userSelect: 'none' }} />
      </div>
      <input type="range" style={{ width: '100%', touchAction: 'pan-y', margin: '8px 0 0', accentColor: '#1677ff' }} aria-label={lang === 'zh' ? '滑动拼图至缺口' : 'Slide the puzzle piece into the gap'} min={0} max={max} step={1} value={position} disabled={disabled} onChange={e => setValue(Number(e.target.value))} />
      <small style={{ opacity: 0.8 }}>{lang === 'zh' ? '拖动拼图或下方滑杆，将拼图对准缺口后点击验证。' : 'Drag the piece or slider to the gap, then verify.'}</small>
    </div>
  )
}
