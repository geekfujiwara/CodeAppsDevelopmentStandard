import { Bot, Building2, CalendarCheck, ClipboardCheck, Handshake, Home, LayoutDashboard, SlidersHorizontal, Target, UserPlus, Users, type LucideIcon } from "lucide-react"

export const PUBLISHER_PREFIX = import.meta.env.VITE_PUBLISHER_PREFIX?.trim() ?? ""
export const CODEAPPS_APP_NAME = import.meta.env.VITE_CODEAPPS_APP_NAME?.trim() || "建設営業コックピット"
export const CODEAPPS_APP_SUBTITLE = import.meta.env.VITE_CODEAPPS_APP_SUBTITLE?.trim() || "次の受注を動かす営業指揮席"
export const CODEAPPS_DOCUMENT_TITLE = import.meta.env.VITE_CODEAPPS_DOCUMENT_TITLE?.trim() || "建設営業コックピット"
export const CODEAPPS_THEME_STORAGE_KEY = import.meta.env.VITE_CODEAPPS_THEME_STORAGE_KEY?.trim() || "construction-sales-theme"
export const FEATURE_FOUNDRY_AGENT = import.meta.env.VITE_FEATURE_FOUNDRY_AGENT === "true"

export type NavItem = { key: string; label: string; path: string }
export type NavSection = { title: string; items: NavItem[] }

// path は router.tsx の子ルートと 1:1 で対応させる
export const NAV_SECTIONS: NavSection[] = [
  {
    title: "営業指揮席",
    items: [
      { key: "today", label: "Today", path: "/today" },
      { key: "dealRoom", label: "案件ルーム", path: "/opportunities" },
      { key: "bidControl", label: "入札管制", path: "/bid-control" },
      { key: "dashboard", label: "Pipeline", path: "/dashboard" },
    ],
  },
  {
    title: "Cowork",
    items: [
      { key: "cowork", label: "ミッションセンター", path: "/cowork" },
      { key: "dailyReports", label: "営業日報", path: "/daily-reports" },
      { key: "activities", label: "営業活動", path: "/activities" },
    ],
  },
  {
    title: "マスター・設定",
    items: [
      { key: "leads", label: "案件リード", path: "/leads" },
      { key: "accounts", label: "発注者", path: "/accounts" },
      { key: "contacts", label: "発注者担当者", path: "/contacts" },
      { key: "targets", label: "受注目標", path: "/targets" },
      { key: "kpiTargets", label: "建設営業KPI", path: "/kpi-targets" },
    ],
  },
]

export const ICON_MAP: Record<string, LucideIcon> = {
  today: Home,
  dealRoom: Handshake,
  bidControl: CalendarCheck,
  dashboard: LayoutDashboard,
  leads: UserPlus,
  activities: CalendarCheck,
  dailyReports: ClipboardCheck,
  cowork: Bot,
  accounts: Building2,
  contacts: Users,
  targets: Target,
  kpiTargets: SlidersHorizontal,
}
