import { cn } from "cn"
import { avatarUrl, type Character } from "./api"

const COLORS = ["bg-rose-500/20 text-rose-700 dark:text-rose-300", "bg-amber-500/20 text-amber-700 dark:text-amber-300", "bg-emerald-500/20 text-emerald-700 dark:text-emerald-300", "bg-sky-500/20 text-sky-700 dark:text-sky-300", "bg-violet-500/20 text-violet-700 dark:text-violet-300", "bg-fuchsia-500/20 text-fuchsia-700 dark:text-fuchsia-300"]

/** The picture, or the initials on a color that belongs to the name. */
export function Avatar({ name, src, className }: { name: string; src?: string; className?: string }) {
  if (src) return <img src={src} alt="" className={cn("shrink-0 rounded-full object-cover", className)} />
  const words = name.trim().split(/\s+/).filter(Boolean)
  const initials = [...(words[0] ?? "?")][0] + (words.length > 1 ? [...words[words.length - 1]][0] : "")
  const color = COLORS[[...name].reduce((sum, c) => sum + c.codePointAt(0)!, 0) % COLORS.length]
  return (
    <span aria-hidden className={cn("grid shrink-0 place-items-center rounded-full font-medium uppercase select-none", color, className)}>
      {initials}
    </span>
  )
}

/** The picture of a character, or of the first few. */
export function Avatars({ cast, className }: { cast: Character[]; className: string }) {
  if (cast.length === 1) return <Avatar name={cast[0].name} src={avatarUrl(cast[0])} className={className} />
  return (
    <span className={cn("grid shrink-0 grid-cols-2 place-content-center place-items-center gap-0.5 text-[0.6rem]", className)}>
      {cast.slice(0, 4).map((c) => (
        <Avatar key={c.id} name={c.name} src={avatarUrl(c)} className="aspect-square w-full" />
      ))}
    </span>
  )
}
