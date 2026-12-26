import { useEffect, useState } from "react"
import { getJson, message } from "./api"

/** ``context``: how much it can hold, in tokens, if it is known */
export type Model = { id: string; name: string; context: number | null }

/** The models of another provider, by its id. The keys are in the settings; without one, ``error`` says so. */
export function useModels(provider: string | null) {
  const [models, setModels] = useState<Model[] | null>(null)
  const [error, setError] = useState("")
  useEffect(() => {
    setModels(null)
    setError("")
    if (!provider) return
    let current = true
    getJson<{ models: Model[] }>(`/api/providers/${provider}/models`).then((r) => current && setModels(r.models), (e) => current && setError(message(e)))
    return () => {
      current = false
    }
  }, [provider])
  return { models, error }
}
