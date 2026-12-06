import { createContext, useContext } from "react"

export interface GuideContextValue {
  openGuide: () => void
  startTour: () => void
}

export const GuideContext = createContext<GuideContextValue | null>(null)

export function useGuide(): GuideContextValue {
  const context = useContext(GuideContext)
  if (!context) throw new Error("useGuide は GuideProvider の内側でのみ使用できます")
  return context
}
