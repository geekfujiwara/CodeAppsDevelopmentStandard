import { useEffect, useState } from "react"
import { Outlet } from "react-router-dom"
import { Button } from "@/components/ui/button"
import { ModeToggle } from "@/components/mode-toggle"
import { Sidebar } from "@/components/sidebar"
import { SidebarProvider, useSidebarContext } from "@/components/sidebar-layout"
import { CalendarDays, Menu, RefreshCw } from "lucide-react"
import { useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { CODEAPPS_APP_NAME, CODEAPPS_APP_SUBTITLE } from "@/config"
import { isDemoMode } from "@/lib/dataverse-client"
import { GuideRouteProvider } from "@/components/guide/guide-route-provider"

type LayoutProps = { showHeader?: boolean }

function LayoutContent({ showHeader = true }: LayoutProps) {
  const [isMobileView, setIsMobileView] = useState(false)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const { isCollapsed, toggleSidebar, toggleMobile, isMobileOpen } = useSidebarContext()
  const queryClient = useQueryClient()
  const todayLabel = new Intl.DateTimeFormat("ja-JP", { month: "long", day: "numeric", weekday: "short" }).format(new Date())

  const handleRefreshAll = async () => {
    setIsRefreshing(true)
    await queryClient.invalidateQueries()
    toast.success("全データを更新しました")
    setIsRefreshing(false)
  }

  useEffect(() => {
    const updateIsMobile = () => setIsMobileView(window.innerWidth < 768)
    updateIsMobile()
    window.addEventListener("resize", updateIsMobile)
    return () => window.removeEventListener("resize", updateIsMobile)
  }, [])

  const handleMenuToggle = () => {
    if (isMobileView) {
      toggleMobile()
    } else {
      toggleSidebar()
    }
  }

  return (
    <div className="min-h-dvh flex flex-col bg-background">
      {showHeader && (
        <header className="cockpit-chrome sticky top-0 z-30 w-full border-b shadow-md">
          <div className="flex h-16 items-center justify-between gap-2 px-3 sm:px-5">
            <div className="flex min-w-0 items-center gap-2 sm:gap-3">
              <Button
                variant="ghost"
                size="icon"
                onClick={handleMenuToggle}
                className="size-9 text-muted-foreground"
                aria-expanded={isMobileView ? isMobileOpen : !isCollapsed}
                aria-label={isMobileView
                  ? (isMobileOpen ? "メニューを閉じる" : "メニューを開く")
                  : (isCollapsed ? "サイドバーを展開" : "サイドバーを折りたたむ")}
              >
                <Menu className="h-5 w-5" />
              </Button>
              <div className="min-w-0">
                <h1 className="truncate text-base font-semibold tracking-tight sm:text-lg" title={CODEAPPS_APP_NAME}>
                  {CODEAPPS_APP_NAME}
                </h1>
                <p className="hidden truncate text-xs text-muted-foreground sm:block">
                  {CODEAPPS_APP_SUBTITLE}
                </p>
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-1.5 sm:gap-3">
              <div className="hidden items-center gap-2 rounded-full border bg-card px-3 py-1.5 text-xs text-muted-foreground md:flex">
                <CalendarDays className="h-3.5 w-3.5 text-primary" />
                <span>{todayLabel}</span>
                <span className="h-1 w-1 rounded-full bg-primary/60" />
                <span>営業指揮席</span>
              </div>
              <Button
                variant="ghost"
                size="icon"
                onClick={handleRefreshAll}
                disabled={isRefreshing}
                aria-label="全データを更新"
                title="全データを更新"
                className="text-muted-foreground"
                aria-busy={isRefreshing}
              >
                <RefreshCw className="h-4 w-4" />
              </Button>
              <ModeToggle />
            </div>
          </div>
        </header>
      )}

      <div className="flex flex-1">
        {/* サイドバー */}
        <Sidebar />

        {/* メインコンテンツエリア */}
        <div className={`flex-1 flex flex-col min-w-0 transition-all duration-300 relative z-0 ${isCollapsed ? 'md:ml-16' : 'md:ml-64'}`}>
          <main className="cockpit-canvas flex min-w-0 flex-1 flex-col overflow-visible">
            <div className="mx-auto w-full min-w-0 max-w-[1720px] flex-1 p-4 sm:p-6 xl:p-8">
              {isDemoMode && (
                <div data-tour="demo-status" className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-primary/30 bg-accent px-4 py-2.5 text-sm text-accent-foreground">
                  <span><strong className="mr-2 font-mono text-[10px] tracking-widest">DEMO</strong>サンプル案件を表示中です。Dataverse とCoworkの実接続は別ゲートで検証します。</span>
                  <span className="font-mono text-[10px] uppercase tracking-widest">Read-only context</span>
                </div>
              )}
              <Outlet />
            </div>
          </main>
        </div>
      </div>
    </div>
  )
}

export default function Layout(props: LayoutProps) {
  return (
    <GuideRouteProvider>
      <SidebarProvider>
        <LayoutContent {...props} />
      </SidebarProvider>
    </GuideRouteProvider>
  )
}
