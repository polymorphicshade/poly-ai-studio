import { ServiceGate } from "@/components/service"
import { DataContext, load } from "./api"
import { Studio } from "./studio"

export default function Framepack() {
  return (
    <ServiceGate id="framepack" load={load}>
      {(data, reload) => (
        <DataContext value={{ ...data, reload }}>
          <Studio />
        </DataContext>
      )}
    </ServiceGate>
  )
}
