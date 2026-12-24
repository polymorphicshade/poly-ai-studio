import { useEffect, useState } from "react"
import { Hint } from "@/components/fields"
import { getJson } from "@/lib/api"
import { API } from "./api"

/** The size a video really gets: the closest supported one. ``from``: what gives it its shape, if that isn't known here. */
export function SizeHint({ width, height, image, from }: { width: number; height: number; image: File | null; from: string | null }) {
  const [size, setSize] = useState<{ width: number; height: number } | null>(null)
  useEffect(() => {
    if (from) return
    let gone = false
    const timer = setTimeout(async () => {
      try {
        const query = new URLSearchParams({ width: String(width), height: String(height) })
        if (image) {
          const picture = await createImageBitmap(image)
          query.set("image_width", String(picture.width))
          query.set("image_height", String(picture.height))
          picture.close()
        }
        const found = await getJson<{ width: number; height: number }>(`${API}/size?${query}`)
        if (!gone) setSize(found)
      } catch {
        if (!gone) setSize(null) // no size to tell
      }
    }, 300)
    return () => {
      gone = true
      clearTimeout(timer)
    }
  }, [width, height, image, from])
  if (from) return <Hint>{`The video takes the shape of ${from}, in about the size of the width.`}</Hint>
  return <Hint>{`${size ? `The video will be ${size.width} × ${size.height}, the closest supported size` : "The closest supported size is used"}${image ? " with the shape of the image. The height isn't used" : ""}.`}</Hint>
}
