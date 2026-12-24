// The simulated network of the benchmarks: one access link shared by every
// connection of a visitor.
import { once } from 'node:events'
import net from 'node:net'

const packet = 1448

/**
 * A TCP relay. A connection opens after one round trip and everything sent
 * arrives half a round trip later. Downstream, all connections with data
 * waiting share the bandwidth packet by packet, as TCP flows do.
 */
export function createLink() {
  const state = { rttMs: 0, kbps: Infinity }
  const waiting = [] // connections with downstream data, served in turns
  let budgetAt = 0
  let timer = null
  // Send every packet that is due by now, then wait for the next one.
  const serve = () => {
    timer = null
    const now = performance.now()
    budgetAt = Math.max(budgetAt, now - 5)
    while (waiting.length && budgetAt <= now) {
      const flow = waiting.shift()
      const chunk = flow.queue[0]
      const part = chunk.subarray(0, packet)
      if (part.length < chunk.length) flow.queue[0] = chunk.subarray(packet)
      else flow.queue.shift()
      budgetAt += part.length * 8 / state.kbps
      flow.deliver(part)
      if (flow.queue.length) waiting.push(flow)
      else if (flow.ended) flow.deliver(null)
    }
    if (waiting.length) timer = setTimeout(serve, Math.max(1, budgetAt - now))
  }
  // Half a round trip later, in order: timers of equal due time may fire in
  // any order.
  const delayed = (to) => {
    const inFlight = []
    return (chunk) => {
      inFlight.push(chunk)
      setTimeout(() => {
        const next = inFlight.shift()
        if (next) to.write(next)
        else to.end()
      }, state.rttMs / 2)
    }
  }
  const upstream = (from, to) => {
    const deliver = delayed(to)
    from.on('data', deliver).on('end', () => deliver(null)).on('error', () => to.destroy())
  }
  const downstream = (from, to) => {
    const flow = { queue: [], ended: false, deliver: delayed(to) }
    from.on('data', (chunk) => {
      flow.queue.push(chunk)
      if (flow.queue.length === 1) waiting.push(flow)
      if (!timer) serve()
    })
    from.on('end', () => {
      flow.ended = true
      if (!flow.queue.length) flow.deliver(null)
    })
    from.on('error', () => to.destroy())
  }
  const listen = async (port) => {
    const server = net.createServer({ pauseOnConnect: true }, (client) => {
      client.setNoDelay(true)
      setTimeout(() => {
        const target = net.connect(port, '127.0.0.1')
        target.setNoDelay(true)
        upstream(client, target)
        downstream(target, client)
        client.resume()
      }, state.rttMs)
    }).listen(0, '127.0.0.1')
    await once(server, 'listening')
    return server
  }
  return { state, listen }
}
