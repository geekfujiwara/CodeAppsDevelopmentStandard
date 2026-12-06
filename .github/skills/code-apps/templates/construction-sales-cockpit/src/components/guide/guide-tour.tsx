import { useCallback, useEffect, useState, type CSSProperties } from "react"
import { createPortal } from "react-dom"
import { useLocation, useNavigate } from "react-router-dom"
import { ArrowLeft, ArrowRight, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { GUIDE_STEPS } from "@/crm/guide"

const PADDING = 8
const CARD_WIDTH = 360

type Rect = { top: number; left: number; width: number; height: number }

function findTarget(target: string | undefined): HTMLElement | null {
  if (!target) return null
  const element = document.querySelector<HTMLElement>(target)
  return element?.getClientRects().length && getComputedStyle(element).visibility === "visible" ? element : null
}

function sameRect(first: Rect | null, second: Rect | null): boolean {
  if (!first || !second) return first === second
  return first.top === second.top && first.left === second.left && first.width === second.width && first.height === second.height
}

function cardStyle(rect: Rect | null): CSSProperties {
  const width = Math.min(CARD_WIDTH, window.innerWidth - 32)
  if (!rect) {
    return {
      width,
      top: Math.round(window.innerHeight / 2 - 120),
      left: Math.round((window.innerWidth - width) / 2),
    }
  }
  const below = rect.top + rect.height + PADDING + 16
  const fitsBelow = below + 220 < window.innerHeight
  const top = fitsBelow ? below : Math.max(16, rect.top - PADDING - 236)
  const left = Math.min(Math.max(16, rect.left), window.innerWidth - width - 16)
  return { width, top: Math.round(top), left: Math.round(left) }
}

export function GuideTour({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate()
  const location = useLocation()
  const [index, setIndex] = useState(0)
  const [rect, setRect] = useState<Rect | null>(null)
  const step = GUIDE_STEPS[index]
  const isLast = index === GUIDE_STEPS.length - 1

  useEffect(() => {
    if (open) setIndex(0)
  }, [open])

  useEffect(() => {
    if (!open || !step?.route) return
    if (location.pathname !== step.route) navigate(step.route)
  }, [open, step, location.pathname, navigate])

  useEffect(() => {
    if (!open) {
      setRect(null)
      return
    }
    let scrolled = false
    const measure = () => {
      const element = findTarget(step?.target)
      if (!element) {
        setRect((previous) => previous === null ? previous : null)
        return
      }
      if (!scrolled) {
        scrolled = true
        const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches
        element.scrollIntoView({ behavior: reducedMotion ? "instant" : "smooth", block: "center" })
      }
      const bounds = element.getBoundingClientRect()
      const next = { top: bounds.top, left: bounds.left, width: bounds.width, height: bounds.height }
      setRect((previous) => sameRect(previous, next) ? previous : next)
    }
    measure()
    const timer = window.setInterval(measure, 200)
    window.addEventListener("resize", measure)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener("resize", measure)
    }
  }, [open, step])

  const finish = useCallback(() => {
    setIndex(0)
    onClose()
  }, [onClose])

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") finish()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [open, finish])

  if (!open || !step) return null

  return createPortal(
    <div className="fixed inset-0 z-[500]" role="dialog" aria-modal="true" aria-label="使い方ガイド">
      {rect ? (
        <div
          className="pointer-events-none absolute rounded-xl ring-2 ring-sidebar-ring"
          style={{
            top: rect.top - PADDING,
            left: rect.left - PADDING,
            width: rect.width + PADDING * 2,
            height: rect.height + PADDING * 2,
            boxShadow: "0 0 0 9999px var(--tour-scrim)",
          }}
        />
      ) : (
        <div className="absolute inset-0 bg-[var(--tour-scrim)]" />
      )}

      <div
        className="cockpit-heading absolute max-h-[calc(100dvh-2rem)] overflow-y-auto rounded-xl border p-5 shadow-xl"
        style={cardStyle(rect)}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-xs font-semibold uppercase tracking-widest text-primary">
              STEP {index + 1} / {GUIDE_STEPS.length}
            </p>
            <p className="mt-1 font-semibold [overflow-wrap:anywhere]">{step.title}</p>
          </div>
          <Button variant="ghost" size="icon" onClick={finish} aria-label="ガイドを終了">
            <X className="h-4 w-4" />
          </Button>
        </div>

        <p className="mt-2 text-sm leading-6 text-muted-foreground [overflow-wrap:anywhere]">{step.body}</p>

        <div className="mt-4 flex items-center justify-between gap-2">
          <Button variant="ghost" size="sm" onClick={finish}>終了</Button>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={index === 0} onClick={() => setIndex((value) => value - 1)}>
              <ArrowLeft className="mr-1 h-4 w-4" />戻る
            </Button>
            <Button size="sm" onClick={() => (isLast ? finish() : setIndex((value) => value + 1))}>
              {isLast ? "完了" : "次へ"}
              {!isLast && <ArrowRight className="ml-1 h-4 w-4" />}
            </Button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  )
}
