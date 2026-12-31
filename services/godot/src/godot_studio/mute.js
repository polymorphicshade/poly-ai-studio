// Goes into the page of every game, before Godot. All sound passes through a volume of its own on its way out, and AI Studio says when that is 0.
// The game runs on as usual and doesn't know. Its own volume settings stay as they are.
{
  const outs = new Map() // for each AudioContext
  let muted = false
  const { connect, disconnect } = AudioNode.prototype
  const out = (to) => {
    if (!(to instanceof AudioDestinationNode && to.context instanceof AudioContext)) return to
    let gain = outs.get(to.context)
    if (!gain) {
      gain = new GainNode(to.context, { gain: muted ? 0 : 1 })
      connect.call(gain, to)
      outs.set(to.context, gain)
    }
    return gain
  }
  AudioNode.prototype.connect = function (to, ...rest) {
    connect.call(this, out(to), ...rest)
    return to instanceof AudioNode ? to : undefined
  }
  AudioNode.prototype.disconnect = function (...args) {
    disconnect.call(this, ...args.map(out))
  }
  addEventListener("message", (e) => {
    if (e.source !== parent || typeof e.data?.muted !== "boolean") return
    muted = e.data.muted
    for (const gain of outs.values()) gain.gain.value = muted ? 0 : 1
  })
}
