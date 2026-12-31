import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"

import { setLang } from "@/i18n/core"
import type { Project } from "@/lib/api"
import { AuthContext, type Me } from "@/lib/auth"
import { ProjectContext } from "@/lib/project"
import GovernancePage from "@/pages/governance"
import { mockFetch, renderRouted } from "@/test/utils"

const ME = (permissions: string[], extra: Partial<Me> = {}): Me => ({
  auth: "accounts", authenticated: true, actor: "kim@example.com", via: "session",
  user: { id: "u1", email: "kim@example.com", name: "Kim", is_admin: false, created_at: "", disabled_at: null,
          last_login_at: null, has_password: true, active: true },
  is_admin: false, memberships: [], permissions: { main: permissions }, installation_permissions: [],
  magic_link_enabled: false, session_expires_at: null, ...extra,
})

function As({ permissions, extra, children }: { permissions: string[]; extra?: Partial<Me>; children: ReactNode }) {
  const project = { id: "id-main", slug: "main", name: "Main", archived: false, permissions, role: "viewer" } as unknown as Project
  return (
    <AuthContext.Provider value={ME(permissions, extra)}>
      <ProjectContext.Provider value={{ slug: "main", project, archived: false }}>{children}</ProjectContext.Provider>
    </AuthContext.Provider>
  )
}

const tabIds = () => [...document.querySelectorAll("[data-governance-tab]")].map((x) => x.getAttribute("data-governance-tab"))
const current = () => document.getElementById("governance")?.getAttribute("data-tab")

afterEach(() => setLang("en"))

describe("Governance hub", () => {
  it("shows every section without accounts and opens the one ?tab= names", async () => {
    mockFetch({})
    renderRouted(<GovernancePage />, "/governance?tab=status")
    expect(tabIds()).toEqual(["members", "audit", "settings", "status", "setup"])
    expect(current()).toBe("status")
    expect(screen.getByRole("link", { name: "System status" })).toHaveAttribute("aria-current", "page")
    expect(screen.getByRole("heading", { level: 1, name: "Status" })).toBeInTheDocument()
  })

  it("starts at Settings without accounts and switches section through the URL", async () => {
    const user = userEvent.setup()
    mockFetch({})
    const { router } = renderRouted(<GovernancePage />, "/governance")
    expect(current()).toBe("settings")
    expect(screen.getByRole("heading", { level: 1, name: "Settings" })).toBeInTheDocument()
    await user.click(screen.getByRole("link", { name: "Audit log" }))
    await waitFor(() => expect(current()).toBe("audit"))
    expect(router.state.location.search).toBe("?tab=audit")
    expect(screen.getByRole("heading", { level: 1, name: "Audit log" })).toBeInTheDocument()
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1)
  })

  it("hides the sections a viewer may not use and never opens one from the URL", () => {
    mockFetch({})
    renderRouted(<As permissions={["project.read"]}><GovernancePage /></As>, "/governance?tab=members")
    expect(tabIds()).toEqual(["status", "setup"])
    expect(current()).toBe("status")
    expect(screen.queryByRole("link", { name: "Members" })).toBeNull()
    expect(screen.queryByRole("link", { name: "Settings" })).toBeNull()
  })

  it("starts an owner at Members; settings stay with the installation admin", () => {
    mockFetch({})
    renderRouted(
      <As permissions={["project.read", "members.manage", "audit.read"]}><GovernancePage /></As>, "/governance")
    expect(tabIds()).toEqual(["members", "audit", "status", "setup"])
    expect(current()).toBe("members")
    expect(screen.getByRole("heading", { level: 1, name: "Members" })).toBeInTheDocument()
  })

  it("gives an installation admin every section", () => {
    mockFetch({})
    renderRouted(
      <As permissions={[]} extra={{ is_admin: true, installation_permissions: ["settings.manage"] }}><GovernancePage /></As>,
      "/governance?tab=settings")
    expect(tabIds()).toEqual(["members", "audit", "settings", "status", "setup"])
    expect(current()).toBe("settings")
  })
})
