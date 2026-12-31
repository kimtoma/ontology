import { lazy, Suspense, useEffect } from "react"
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router"

import { AuthGate, RequireAuth } from "@/components/auth-gate"
import { DefaultProjectRedirect, ProjectRoute, ProjectsRoute } from "@/components/project-scope"
import { EmptyState } from "@/components/empty-state"
import { Skeleton } from "@/components/ui/skeleton"
import AuthorityPage from "@/pages/authority"
import ConnectPage from "@/pages/connect"
import EvaluationPage from "@/pages/evaluation"
import GovernancePage from "@/pages/governance"
import ProjectsPage from "@/pages/projects"
import { InstallationAuditPage, ProjectAuditPage } from "@/pages/audit"
import InvitePage from "@/pages/invite"
import LoginPage from "@/pages/login"
import MembersPage from "@/pages/members"
import UsersPage from "@/pages/users"
import HomePage from "@/pages/home"
import IndexPage from "@/pages/overview"
import OntologyPage from "@/pages/ontology"
import ReviewPage from "@/pages/review"
import SourcesPage from "@/pages/sources"
import SettingsPage from "@/pages/settings"
import StatusPage from "@/pages/status"
import { pagePathname, projectPath, pathnameProject } from "@/lib/project"
import { legacyTarget } from "@/lib/routes"
import { useT } from "@/i18n"

// three.js and the force-graph libraries only load with this page
const GraphPage = lazy(() => import("@/pages/graph"))
const PlaygroundPage = lazy(() => import("@/pages/playground"))

/** `/p/<slug>/runs` -> `/p/<slug>/sources` (and /build, /exports, /verify, /concepts), see legacyTarget. */
function LegacyRedirect() {
  const { pathname, search } = useLocation()
  const target = legacyTarget(pagePathname(pathname), search)
  return target ? <Navigate to={projectPath(pathnameProject(pathname), target)} replace /> : null
}

const OLD_TABS = ["sources", "runs", "concepts", "graph", "exports", "status"]

/** Links to the first UI (/ui/#runs) land on the matching route. */
function LegacyHashRedirect() {
  const navigate = useNavigate()
  useEffect(() => {
    const tab = window.location.hash.slice(1)
    if (OLD_TABS.includes(tab)) navigate(legacyTarget(`/${tab}`, "") ?? `/${tab}`, { replace: true })
  }, [navigate])
  return null
}

const lazyPage = (Page: React.ComponentType) => (
  /* graph and playground fill the area under the 3.5 rem header edge to edge (fullBleed in the
     shell), so the fallback fills it too: no inset box that jumps to the final canvas */
  <Suspense fallback={<Skeleton id="page-loading" className="h-[calc(100svh-3.5rem)] rounded-none" />}>
    <Page />
  </Suspense>
)

export default function App() {
  const t = useT()
  return (
    <AuthGate>
      <LegacyHashRedirect />
      <Routes>
        <Route path="login" element={<LoginPage />} />
        <Route path="invite" element={<InvitePage />} />
        <Route element={<RequireAuth />}>
          <Route path="projects" element={<ProjectsRoute />}>
            <Route index element={<ProjectsPage />} />
          </Route>
          <Route path="users" element={<ProjectsRoute />}>
            <Route index element={<UsersPage />} />
            <Route path="audit" element={<InstallationAuditPage />} />
          </Route>
          <Route path="p/:project" element={<ProjectRoute />}>
            <Route index element={<IndexPage />} />
            <Route path="setup" element={<HomePage />} />
            <Route path="review" element={<ReviewPage />} />
            <Route path="sources" element={<SourcesPage />} />
            <Route path="ontology" element={<OntologyPage />} />
            <Route path="graph" element={lazyPage(GraphPage)} />
            <Route path="playground" element={lazyPage(PlaygroundPage)} />
            <Route path="eval" element={<EvaluationPage />} />
            <Route path="connect" element={<ConnectPage />} />
            <Route path="governance" element={<GovernancePage />} />
            <Route path="authority" element={<AuthorityPage />} />
            <Route path="status" element={<StatusPage />} />
            <Route path="members" element={<MembersPage />} />
            <Route path="audit" element={<ProjectAuditPage />} />
            <Route path="runs" element={<LegacyRedirect />} />
            <Route path="concepts" element={<LegacyRedirect />} />
            <Route path="build" element={<LegacyRedirect />} />
            <Route path="exports" element={<LegacyRedirect />} />
            <Route path="verify" element={<LegacyRedirect />} />
            <Route path="settings" element={<SettingsPage />} />
            <Route path="*" element={<EmptyState title={t("shell.pageMissing")} hint={t("shell.pageMissing.hint")} />} />
          </Route>
          {/* /ui/, /ui/sources?lang=ko, /ui/runs ...: the same page of the default project */}
          <Route path="*" element={<DefaultProjectRedirect />} />
        </Route>
      </Routes>
    </AuthGate>
  )
}
