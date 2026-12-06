import type { ReactNode } from "react"
import { GuideProvider } from "@/components/guide/guide-provider"

export function GuideRouteProvider({ children }: { children: ReactNode }) {
  return <GuideProvider>{children}</GuideProvider>
}
