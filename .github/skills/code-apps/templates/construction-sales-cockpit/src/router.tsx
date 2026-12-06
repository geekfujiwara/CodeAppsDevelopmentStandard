import { createHashRouter, Navigate } from "react-router-dom"
import { lazy, Suspense, type ReactNode } from "react"
import Layout from "@/pages/_layout"
import { PageLoading } from "@/components/page-loading"

const Dashboard = lazy(() => import("@/pages/pipeline"))
const Today = lazy(() => import("@/pages/today"))
const Cowork = lazy(() => import("@/pages/cowork"))
const BidControl = lazy(() => import("@/pages/bid-control"))
const Opportunities = lazy(() => import("@/pages/opportunities"))
const OpportunityDetail = lazy(() => import("@/pages/opportunity-detail"))
const Records = lazy(() => import("@/pages/records"))
const RecordDetail = lazy(() => import("@/pages/record-detail"))
const NotFound = lazy(() => import("@/pages/not-found"))

// IMPORTANT: Do not remove or modify the code below!
// Normalize URL when hosted in Power Apps (remove trailing index.html)
if (location.pathname.endsWith("/index.html")) {
  const base = new URL(".", location.href).pathname;
  history.replaceState(null, "", base + location.search + location.hash);
}

const page = (node: ReactNode) => <Suspense fallback={<PageLoading />}>{node}</Suspense>

export const router = createHashRouter([
  {
    path: "/",
    element: <Layout />,
    children: [
      { index: true, element: <Navigate to="/today" replace /> },
      { path: "today", element: page(<Today />) },
      { path: "dashboard", element: page(<Dashboard />) },
      { path: "cowork", element: page(<Cowork />) },
      { path: "bid-control", element: page(<BidControl />) },
      { path: "opportunities", element: page(<Opportunities />) },
      { path: "opportunities/:id", element: page(<OpportunityDetail />) },
      { path: "leads", element: page(<Records entity="lead" />) },
      { path: "leads/:id", element: page(<RecordDetail entity="lead" />) },
      { path: "activities", element: page(<Records entity="activity" />) },
      { path: "activities/:id", element: page(<RecordDetail entity="activity" />) },
      { path: "daily-reports", element: page(<Records entity="dailyReport" />) },
      { path: "daily-reports/:id", element: page(<RecordDetail entity="dailyReport" />) },
      { path: "accounts", element: page(<Records entity="account" />) },
      { path: "accounts/:id", element: page(<RecordDetail entity="account" />) },
      { path: "contacts", element: page(<Records entity="contact" />) },
      { path: "contacts/:id", element: page(<RecordDetail entity="contact" />) },
      { path: "targets", element: page(<Records entity="target" />) },
      { path: "targets/:id", element: page(<RecordDetail entity="target" />) },
      { path: "kpi-targets", element: page(<Records entity="kpiTarget" />) },
      { path: "kpi-targets/:id", element: page(<RecordDetail entity="kpiTarget" />) },
      { path: "*", element: page(<NotFound />) },
    ],
  },
])
