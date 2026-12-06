import type { ReactNode } from "react"
import { HelpCircle } from "lucide-react"
import { Button } from "@/components/ui/button"
import { useGuide } from "@/components/guide/guide-context"

interface PageHeaderProps {
  title: string
  description?: string
  actions?: ReactNode
  eyebrow?: string
}

export function PageHeader({ title, description, actions, eyebrow }: PageHeaderProps) {
  const { openGuide } = useGuide()
  return (
    <div className="cockpit-heading flex flex-wrap items-end justify-between gap-4 rounded-2xl border px-5 py-5 shadow-sm sm:px-7 sm:py-6">
      <div className="min-w-0">
        {eyebrow && <p className="mb-2 flex items-center gap-2 font-mono text-xs font-semibold uppercase tracking-widest text-primary before:size-1.5 before:shrink-0 before:rounded-full before:bg-current">{eyebrow}</p>}
        <h1 className="text-2xl font-bold tracking-tight [overflow-wrap:anywhere] sm:text-3xl">{title}</h1>
        {description && <p className="mt-1 text-sm leading-6 text-muted-foreground">{description}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {actions}
        <Button variant="ghost" size="sm" onClick={openGuide} data-tour="guide">
          <HelpCircle className="h-4 w-4" />使い方
        </Button>
      </div>
    </div>
  )
}
