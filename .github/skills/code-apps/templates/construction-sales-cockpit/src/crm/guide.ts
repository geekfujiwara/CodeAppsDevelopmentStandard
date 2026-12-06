import { Bot, Building2, ClipboardCheck, LayoutDashboard, ShieldCheck, Target, type LucideIcon } from "lucide-react"

export const GUIDE_STORAGE_KEY = "construction-sales-guide-seen"
export const V3_GUIDE_STORAGE_KEY = "construction-sales-guide-seen-v3"

export interface GuideSlide {
  id: string
  icon: LucideIcon
  title: string
  lead: string
  points: string[]
}

export const GUIDE_SLIDES: GuideSlide[] = [
  {
    id: "welcome",
    icon: Building2,
    title: "建設営業コックピットへようこそ",
    lead: "案件、発注者、営業活動、受注目標を Cowork と一緒に扱う営業支援アプリです。",
    points: ["案件パイプラインと障害を確認します", "営業日報から建設営業KPIを更新します", "確認後にCRMへ登録するCoworkを利用します"],
  },
  {
    id: "dashboard",
    icon: LayoutDashboard,
    title: "Todayから始める",
    lead: "期限、接点、Cowork成果物をまとめ、次に動かす3案件から営業を始めます。",
    points: ["今日の3アクションを確認します", "日程・下書き・Coworkへその場で進みます", "Morning Pulseで新しい事実を追います"],
  },
  {
    id: "construction-kpi",
    icon: Target,
    title: "入札・KPIを因果で見る",
    lead: "入札管制とPipelineで、期限・準備・提案・KPIを同じ判断面にまとめます。",
    points: ["入札準備ゲートの不足を確認します", "案件重力マップで期限と確度を俯瞰します", "KPIから次の営業行動へ戻します"],
  },
  {
    id: "daily-report",
    icon: ClipboardCheck,
    title: "営業日報を登録",
    lead: "メールやTeamsの情報と案件活動から、建設営業日報の項目を準備できます。",
    points: ["報告日と案件を確認します", "入札・提案・訪問・原価差異を確認します", "承認後に営業日報へ登録します"],
  },
  {
    id: "cowork",
    icon: Bot,
    title: "Coworkで調査と準備",
    lead: "商談準備、営業活動同期、障害レビュー、入札準備レビューをCoworkへ依頼できます。",
    points: ["調査と下書きは自動化できます", "CRM登録やステージ変更は確認後です", "メール送信と予定作成も確認後です"],
  },
  {
    id: "safety",
    icon: ShieldCheck,
    title: "データと確認を守る",
    lead: "デモモードではサンプル案件を操作し、実運用ではDataverseとCoworkの別ゲートで検証します。",
    points: ["確認できない値は推測しません", "削除と外部送信は利用者が決めます", "実データ接続後も権限を利用者単位で確認します"],
  },
]

export type GuidePlacement = "top" | "right" | "bottom" | "left" | "center"

export interface GuideStep {
  title: string
  body: string
  route?: "/today" | "/dashboard" | "/opportunities" | "/bid-control" | "/cowork"
  target?: string
  placement: GuidePlacement
}

export const GUIDE_STEPS: GuideStep[] = [
  {
    title: "建設営業コックピットへようこそ",
    body: "案件、発注者、営業活動、受注目標を Cowork と一緒に扱う営業支援アプリです。この案内では主要な画面と操作を順番に確認します。",
    placement: "center",
  },
  {
    title: "営業指揮席",
    body: "左メニューのTodayから始めます。案件の管理ではなく、その日に受注を動かすための仕事面として使います。",
    route: "/today",
    target: "[data-tour='nav-today']",
    placement: "right",
  },
  {
    title: "今日の3アクション",
    body: "期限、停滞、金額、確度から、今日動かす案件を3件だけ表示します。ここから日程調整、下書き、案件ルームへ進みます。",
    route: "/today",
    target: "[data-tour='today-next-actions']",
    placement: "bottom",
  },
  {
    title: "案件を絞り込む",
    body: "案件ルームの入口では、ステージ・担当者・発注者を絞り、準備度と期限を見てから詳細へ入れます。",
    route: "/opportunities",
    target: "[data-tour='opportunities-toolbar']",
    placement: "bottom",
  },
  {
    title: "入札管制",
    body: "提出期限だけでなく、提案・期限遵守・入札準備・原価差異のゲートで、入札漏れを未然に見つけます。",
    route: "/bid-control",
    target: "[data-tour='bid-control-signals']",
    placement: "bottom",
  },
  {
    title: "PipelineとKPIの因果",
    body: "目標、受注、Commit、Best Case、Pipeline、不足を分解し、案件の期限と確度を重力マップで確認します。",
    route: "/dashboard",
    target: "[data-tour='pipeline-waterfall']",
    placement: "bottom",
  },
  {
    title: "Coworkの確認境界",
    body: "調査や下書きは自動化できますが、CRMへの登録、ステージ変更、メール送信、予定作成は利用者の確認前には実行しません。",
    route: "/cowork",
    target: "[data-tour='cowork-safety']",
    placement: "bottom",
  },
  {
    title: "Mission Center",
    body: "対象案件、成果物、参照ソースを決め、確認済みの依頼文を公式Copilot Coworkへ渡します。",
    route: "/cowork",
    target: "[data-tour='cowork-processes']",
    placement: "top",
  },
  {
    title: "いつでも使い方を確認",
    body: "各画面右上の「使い方」から、この案内を最初から確認できます。デモモードではサンプル案件を安全に操作できます。",
    route: "/cowork",
    target: "[data-tour='guide']",
    placement: "bottom",
  },
]
