import type { LucideIcon } from "lucide-react"
import { Card, CardContent } from "@/components/ui/card"
import { Progress } from "@/components/ui/progress"
import { cn } from "@/lib/utils"

interface KpiCardProps {
  label: string
  value: string
  hint?: string
  icon?: LucideIcon
  progress?: number
  tone?: "default" | "good" | "warn" | "bad"
  delta?: string
  nextAction?: string
  accent?: string
}

const TONE: Record<NonNullable<KpiCardProps["tone"]>, string> = {
  default: "bg-accent text-accent-foreground",
  good: "bg-success/10 text-success",
  warn: "bg-warning/10 text-warning",
  bad: "bg-destructive/10 text-destructive",
}

export function KpiCard({ label, value, hint, icon: Icon, progress, tone = "default", delta, nextAction, accent }: KpiCardProps) {
  return (
    <Card className="min-w-0 overflow-hidden py-0">
      {accent && <div className="h-1 w-full" style={{ backgroundColor: accent }} />}
      <CardContent className="space-y-2 p-4">
        <div className="flex items-center justify-between gap-2">
          <p className="min-w-0 text-xs font-medium text-muted-foreground">{label}</p>
          {Icon && (
            <span className={cn("grid size-8 shrink-0 place-items-center rounded-lg", TONE[tone])} aria-hidden="true">
              <Icon className="size-4" />
            </span>
          )}
        </div>
        <div className="flex items-end justify-between gap-3">
          <p className="min-w-0 text-2xl font-semibold tracking-tight tabular-nums [overflow-wrap:anywhere]">{value}</p>
          {delta && <span className="rounded-full bg-muted px-2 py-1 font-mono text-[10px] text-muted-foreground">{delta}</span>}
        </div>
        {progress !== undefined && <Progress value={Math.min(progress * 100, 100)} />}
        {hint && <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">{hint}</p>}
        {nextAction && <p className="border-t pt-2 text-[11px] leading-5 text-muted-foreground"><span className="mr-1 font-semibold">NEXT</span>{nextAction}</p>}
      </CardContent>
    </Card>
  )
}
