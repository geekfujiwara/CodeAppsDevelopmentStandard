import { Hourglass } from "lucide-react"
import { cn } from "@/lib/utils"

export function LoadingStatus({ label, detail, className }: { label: string; detail?: string; className?: string }) {
  return (
    <div role="status" className={cn("flex items-center gap-3 text-left", className)}>
      <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-accent text-accent-foreground" aria-hidden="true">
        <Hourglass className="size-4" />
      </span>
      <div className="min-w-0">
        <p className="text-sm font-semibold [overflow-wrap:anywhere]">{label}</p>
        {detail && <p className="mt-1 text-xs leading-5 text-muted-foreground [overflow-wrap:anywhere]">{detail}</p>}
      </div>
    </div>
  )
}

export function PageLoading() {
  return (
    <div className="grid min-h-60 place-items-center rounded-2xl border bg-card p-6 text-card-foreground">
      <LoadingStatus label="画面を読み込んでいます" />
    </div>
  )
}
