/** Skeletons. Points are 0 to 1 of the image, in OpenPose's COCO-18 order; the server draws the control map from them, this only shows them. */
import type { Person, Points, Pose } from "./api"

const LIMBS = [[2, 3], [2, 6], [3, 4], [4, 5], [6, 7], [7, 8], [2, 9], [9, 10], [10, 11], [2, 12], [12, 13], [13, 14], [2, 1], [1, 15], [15, 17], [1, 16], [16, 18]]
const COLORS = [[255, 0, 0], [255, 85, 0], [255, 170, 0], [255, 255, 0], [170, 255, 0], [85, 255, 0], [0, 255, 0], [0, 255, 85], [0, 255, 170], [0, 255, 255], [0, 170, 255], [0, 85, 255], [0, 0, 255], [85, 0, 255], [170, 0, 255], [255, 0, 255], [255, 0, 170], [255, 0, 85]]
const HAND = [[0, 1], [1, 2], [2, 3], [3, 4], [0, 5], [5, 6], [6, 7], [7, 8], [0, 9], [9, 10], [10, 11], [11, 12], [0, 13], [13, 14], [14, 15], [15, 16], [0, 17], [17, 18], [18, 19], [19, 20]]
/** Left and right of the same joint. */
const PAIRS = [[2, 5], [3, 6], [4, 7], [8, 11], [9, 12], [10, 13], [14, 15], [16, 17]]
const STANDING: [number, number][] = [
  [0.5, 0.14], [0.5, 0.24], [0.42, 0.24], [0.39, 0.38], [0.37, 0.51], [0.58, 0.24], [0.61, 0.38], [0.63, 0.51], [0.45, 0.52],
  [0.45, 0.71], [0.45, 0.9], [0.55, 0.52], [0.55, 0.71], [0.55, 0.9], [0.48, 0.12], [0.52, 0.12], [0.46, 0.13], [0.54, 0.13],
]
export const JOINTS = ["nose", "neck", "right shoulder", "right elbow", "right wrist", "left shoulder", "left elbow", "left wrist", "right hip", "right knee", "right ankle", "left hip", "left knee", "left ankle", "right eye", "left eye", "right ear", "left ear"]
const [NOSE, RIGHT_WRIST, LEFT_WRIST] = [0, 4, 7]

const withPerson = (pose: Pose, index: number, change: (person: Person) => Person): Pose => ({ ...pose, people: pose.people.map((p, i) => (i === index ? change(p) : p)) })

/** Another standing figure, next to the ones there are. */
export function addFigure(pose: Pose): Pose {
  const narrow = Math.min(1, 0.75 / (pose.width / pose.height)) // the figure is drawn for a 3:4 image
  const aside = [0, 0.24, -0.24, 0.12, -0.12][pose.people.length % 5]
  return { ...pose, people: [...pose.people, { body: STANDING.map(([x, y]) => [0.5 + (x - 0.5) * narrow + aside, y]) }] }
}

export function mirrorFigure(pose: Pose, index: number): Pose {
  const flip = (points?: Points[]) => points?.map((q): Points => q && [1 - q[0], q[1]])
  return withPerson(pose, index, (p) => {
    const body = flip(p.body)!
    for (const [a, b] of PAIRS) [body[a], body[b]] = [body[b], body[a]]
    return { ...p, body, left_hand: flip(p.right_hand), right_hand: flip(p.left_hand), face: flip(p.face) }
  })
}

export const hideJoint = (pose: Pose, index: number, joint: number): Pose => withPerson(pose, index, (p) => ({ ...p, body: p.body.map((q, i) => (i === joint ? null : q)) }))

/** Moves a joint, or with ``joint`` null the figure. A hand goes along with its wrist, and the face with the nose. */
export function move(pose: Pose, index: number, joint: number | null, dx: number, dy: number): Pose {
  const shift = (points: Points[] | undefined, on: boolean) => (on ? points?.map((q): Points => q && [q[0] + dx, q[1] + dy]) : points)
  const all = joint === null
  return withPerson(pose, index, (p) => ({
    body: all ? shift(p.body, true)! : p.body.map((q, i) => (i === joint && q ? [q[0] + dx, q[1] + dy] : q)),
    right_hand: shift(p.right_hand, all || joint === RIGHT_WRIST),
    left_hand: shift(p.left_hand, all || joint === LEFT_WRIST),
    face: shift(p.face, all || joint === NOSE),
  }))
}

/** The joint closest to a point, within ``reach`` pixels of a view of this size. The ``selected`` figure goes first. */
export function jointAt(pose: Pose, [x, y]: [number, number], view: { width: number; height: number }, selected: number, reach = 14) {
  let best: { person: number; joint: number } | null = null
  let nearest = reach
  const order = pose.people.map((_, i) => i).sort((a, b) => Number(b === selected) - Number(a === selected))
  for (const person of order) {
    pose.people[person].body.forEach((q, joint) => {
      if (!q) return
      const distance = Math.hypot((q[0] - x) * view.width, (q[1] - y) * view.height)
      if (distance >= nearest) return
      nearest = distance
      best = { person, joint }
    })
  }
  return best as { person: number; joint: number } | null
}

export function drawPose(ctx: CanvasRenderingContext2D, pose: Pose, selected: number, hands: boolean) {
  const { width: W, height: H } = ctx.canvas
  const s = Math.max(W, H) / 512
  const stick = Math.max(2, 4 * s)
  const at = (q: Points | undefined): [number, number] | null => (q && q[0] >= 0 && q[1] >= 0 ? [q[0] * W, q[1] * H] : null)
  const line = (a: [number, number] | null, b: [number, number] | null, color: string, width: number) => {
    if (!a || !b) return
    ctx.strokeStyle = color
    ctx.lineWidth = width
    ctx.beginPath()
    ctx.moveTo(...a)
    ctx.lineTo(...b)
    ctx.stroke()
  }
  const dot = (p: [number, number] | null, radius: number) => {
    if (!p) return
    ctx.beginPath()
    ctx.arc(p[0], p[1], radius, 0, Math.PI * 2)
    ctx.fill()
  }
  ctx.lineCap = "round"
  pose.people.forEach((person, index) => {
    LIMBS.forEach(([a, b], i) => line(at(person.body[a - 1]), at(person.body[b - 1]), `rgb(${COLORS[i].map((v) => Math.round(v * 0.6)).join(",")})`, stick * 2))
    person.body.forEach((q, i) => {
      const p = at(q)
      ctx.fillStyle = `rgb(${COLORS[i].join(",")})`
      dot(p, stick)
      if (!p || index !== selected) return
      ctx.strokeStyle = "rgba(255, 255, 255, 0.85)"
      ctx.lineWidth = 1.5
      ctx.beginPath()
      ctx.arc(p[0], p[1], stick + 4, 0, Math.PI * 2)
      ctx.stroke()
    })
    if (!hands) return
    for (const hand of [person.left_hand, person.right_hand]) {
      if (!hand?.length) continue
      HAND.forEach(([a, b], i) => line(at(hand[a]), at(hand[b]), `hsl(${(360 * i) / HAND.length} 100% 50%)`, Math.max(1, 2 * s)))
      ctx.fillStyle = "rgb(0, 0, 255)"
      for (const q of hand) dot(at(q), Math.max(1, 3 * s))
    }
    ctx.fillStyle = "#fff"
    for (const q of person.face ?? []) dot(at(q), Math.max(1, 2.5 * s))
  })
}
