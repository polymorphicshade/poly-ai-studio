export type Clip = { file: File; seconds: number | null }

async function decode(data: ArrayBuffer): Promise<AudioBuffer> {
  const context = new AudioContext()
  try {
    return await context.decodeAudioData(data)
  } finally {
    context.close()
  }
}

/** The clip with its length, or without one if the browser can't decode it (the service may still). */
export async function readClip(file: File): Promise<Clip> {
  try {
    return { file, seconds: (await decode(await file.arrayBuffer())).duration }
  } catch {
    return { file, seconds: null }
  }
}

/** Mono 16-bit WAV, which every service can read. */
export function encodeWav(channels: Float32Array[], rate: number): Blob {
  const length = channels[0]?.length ?? 0
  const view = new DataView(new ArrayBuffer(44 + length * 2))
  const text = (offset: number, s: string) => [...s].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)))
  text(0, "RIFF")
  view.setUint32(4, 36 + length * 2, true)
  text(8, "WAVEfmt ")
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, rate, true)
  view.setUint32(28, rate * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  text(36, "data")
  view.setUint32(40, length * 2, true)
  for (let i = 0; i < length; i++) {
    const sample = channels.reduce((sum, c) => sum + c[i], 0) / channels.length
    view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, sample)) * 0x7fff, true)
  }
  return new Blob([view], { type: "audio/wav" })
}

/** Starts recording. ``stop`` gives the clip. */
export async function record(): Promise<{ stop: () => Promise<Clip> }> {
  if (!navigator.mediaDevices) throw new Error("Browsers only allow recording on HTTPS pages or on localhost. Turn on HTTPS in AI Studio's .env file, or upload a clip.")
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
  const recorder = new MediaRecorder(stream)
  const chunks: Blob[] = []
  recorder.ondataavailable = (e) => chunks.push(e.data)
  recorder.start()
  return {
    stop: () =>
      new Promise((resolve, reject) => {
        recorder.onstop = async () => {
          for (const track of stream.getTracks()) track.stop()
          try {
            const audio = await decode(await new Blob(chunks).arrayBuffer())
            const channels = Array.from({ length: audio.numberOfChannels }, (_, i) => audio.getChannelData(i))
            resolve({ file: new File([encodeWav(channels, audio.sampleRate)], "recording.wav", { type: "audio/wav" }), seconds: audio.duration })
          } catch {
            reject(new Error("The recording could not be read"))
          }
        }
        recorder.stop()
      }),
  }
}
