import { useState, useEffect } from "react";
import { NavLink } from "react-router-dom";
import { cn } from "@/lib/utils";
import { useSidebarContext } from "./sidebar-layout";
import { NAV_SECTIONS, ICON_MAP } from "@/config";
import { LayoutDashboard } from "lucide-react";

export function Sidebar() {
  const { isCollapsed, isMobileOpen, closeMobile } = useSidebarContext();
  const [isMobile, setIsMobile] = useState(false);
  const compact = isCollapsed && !isMobile;

  useEffect(() => {
    const checkMobile = () => setIsMobile(window.innerWidth < 768);
    checkMobile();
    window.addEventListener("resize", checkMobile);
    return () => window.removeEventListener("resize", checkMobile);
  }, []);

  useEffect(() => {
    if (!isMobile) {
      closeMobile();
    }
  }, [isMobile, closeMobile]);

  const positionClasses = "top-16 h-[calc(100dvh-4rem)]";

  const navItems = NAV_SECTIONS.map((section) => ({
    title: section.title,
    items: section.items.map((item) => ({
      key: item.key,
      icon: ICON_MAP[item.key] ?? LayoutDashboard,
      label: item.label,
      path: item.path,
    })),
  }));

  return (
    <>
      {/* モバイル用オーバーレイ */}
      {isMobileOpen && (
        <div
          className="fixed inset-x-0 bottom-0 top-16 z-40 bg-[var(--tour-scrim)] md:hidden"
          onClick={closeMobile}
          aria-hidden="true"
        />
      )}

      {/* サイドバー */}
      <aside
        className={cn(
          "fixed left-0 z-40 flex flex-col overflow-visible border-r border-sidebar-border bg-sidebar text-sidebar-foreground shadow-lg transition-all duration-200 ease-in-out",
          compact ? "w-16" : "w-64",
          // モバイルでは完全に隠す/表示
          "max-md:transition-transform",
          isMobileOpen ? "max-md:translate-x-0" : "max-md:invisible max-md:-translate-x-full",
          positionClasses,
        )}
      >
        <div className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
          <nav
            aria-label="主要ナビゲーション"
            data-tour="sidebar-nav"
            className={cn(
              "space-y-6 overflow-visible",
              compact ? "p-1" : "p-3",
            )}
          >
            {navItems.map((section, idx) => (
              <div key={idx} className="space-y-1">
                {/* カテゴリー区切り線（折りたたみ時のみ表示） */}
                {compact && idx > 0 && (
                  <div className="mx-2 my-2 border-t border-sidebar-border" />
                )}

                {/* カテゴリーラベル */}
                <div
                  className={cn(
                    "px-3 py-2 transition-all duration-300",
                    compact
                      ? "opacity-0 h-0 overflow-hidden"
                      : "opacity-100",
                  )}
                >
                  <h3 className="text-[10px] font-semibold uppercase tracking-[0.22em] text-spotlight-muted">
                    {section.title}
                  </h3>
                </div>

                {/* ナビゲーションアイテム */}
                {section.items.map((item) => {
                  const normalizedPath = item.path
                    ? item.path === "/" || item.path.startsWith("/")
                      ? item.path
                      : `/${item.path}`
                    : undefined;

                  const baseClasses = cn(
                    "flex items-center rounded-lg transition-all duration-200 group relative",
                    compact
                      ? "mx-2 px-2 py-2.5 justify-center"
                      : "mx-0 px-3 py-2.5 gap-3",
                  );

                  const labelNode = (
                    <span
                      className={cn(
                        "font-medium transition-all duration-300 whitespace-nowrap",
                        compact
                          ? "opacity-0 w-0 overflow-hidden"
                          : "opacity-100",
                      )}
                    >
                      {item.label}
                    </span>
                  );

                  const tooltipNode = compact ? (
                    <div className="fixed left-[4.5rem] px-3 py-1.5 bg-popover text-popover-foreground text-sm rounded-md shadow-lg border border-border opacity-0 group-hover:opacity-100 transition-opacity duration-200 pointer-events-none whitespace-nowrap z-[200]">
                      {item.label}
                    </div>
                  ) : null;

                  if (!normalizedPath) return null;

                  return (
                    <NavLink
                      key={normalizedPath}
                      to={normalizedPath}
                      data-tour={`nav-${item.key}`}
                      end={normalizedPath === "/"}
                      className={({ isActive }) =>
                        cn(
                          baseClasses,
                          "cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sidebar-ring",
                          isActive
                            ? "bg-sidebar-accent text-sidebar-accent-foreground ring-1 ring-sidebar-ring/50 [&>svg]:text-sidebar-primary"
                            : "hover:bg-sidebar-accent/70 hover:text-sidebar-accent-foreground",
                        )
                      }
                      title={compact ? item.label : undefined}
                      onClick={() => {
                        if (isMobile) closeMobile();
                      }}
                    >
                      <item.icon className="h-5 w-5 shrink-0" />
                      {labelNode}
                      {tooltipNode}
                    </NavLink>
                  );
                })}
              </div>
            ))}
          </nav>
        </div>

        {!compact && (
          <div className="border-t border-sidebar-border px-4 py-3 text-xs text-spotlight-muted">
            判断 → 委任 → 承認 → 反映
          </div>
        )}
      </aside>
    </>
  );
}
