import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"
import { Toaster } from "sonner"

import { setLang } from "@/i18n/core"
import type { Me } from "@/lib/auth"
import { AuthContext } from "@/lib/auth"
import type { Project, Source, SourceGrade } from "@/lib/api"
import { ProjectContext } from "@/lib/project"
import SourcesPage from "@/pages/sources"
import { mockFetch, renderPage } from "@/test/utils"

const grade = (over: Partial<SourceGrade> = {}): SourceGrade => ({
  effective: "R", detected: "C", detected_at: "2026-12-03T01:00:00Z", confirmed: null, confirmed_by: null,
  confirmed_at: null, findings: {}, ...over,
})

const base = { locator: "/d", database: null, built: true, uploaded: false, created_at: "2026-12-01T00:00:00Z",
               last_run: null, active_run: null }
const SRC = (name: string, kind: string, g?: SourceGrade): Source =>
  ({ ...base, name, kind, ...(g ? { grade: g } : {}) }) as Source

const GRADED = [
  SRC("a", "files", grade({ findings: { columns: [
    { table: "customers", column: "rrn_no", grade: "R", rule: "rrn" },
    { table: "customers", column: "mail", grade: "C", rule: "email" },
    { table: "customers", column: "zzz", grade: "S", rule: "weird_rule" }] } })),
  SRC("b", "documents", grade({ detected: "O", findings: { documents: [
    { document: "policy.pdf", grade: "S", rules: ["marked_internal", "name"] }] } })),
  SRC("c", "database", grade({ effective: "C", confirmed: "C", confirmed_by: "kim@example.com",
                                 confirmed_at: "2026-12-03T02:00:00Z" })),
  SRC("d", "files", grade({ detected: null, detected_at: null })),
]
const PLAIN = [SRC("a", "files"), SRC("b", "documents")]

afterEach(() => setLang("en"))

describe("Sources without grade", () => {
  it("shows no grade column, checkbox or name button", async () => {
    mockFetch({ "GET /sources": { sources: PLAIN } })
    renderPage(<SourcesPage />)
    await screen.findByText("a")
    expect(screen.queryByRole("columnheader", { name: "Grade" })).toBeNull()
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0)
    expect(screen.queryByRole("button", { name: /Details of/ })).toBeNull()
  })
})

describe("Sources with grade", () => {
  it("shows the chips and the detected line", async () => {
    mockFetch({ "GET /sources": { sources: GRADED } })
    renderPage(<SourcesPage />)
    await screen.findByText("Confidential")
    const rowA = document.querySelector("[data-source=a]") as HTMLElement
    expect(within(rowA).getByText("Restricted · unconfirmed")).toBeInTheDocument()
    expect(within(rowA).getByText("Detected: Confidential")).toBeInTheDocument()
    expect(rowA.querySelector("[data-grade=R][data-confirmed=false]")).not.toBeNull()
    const rowC = document.querySelector("[data-source=c]") as HTMLElement
    expect(rowC.querySelector("[data-grade=C][data-confirmed=true]")).not.toBeNull()
    const rowD = document.querySelector("[data-source=d]") as HTMLElement
    expect(within(rowD).getByText("Not built yet")).toBeInTheDocument()
  })

  it("confirms the detected grades of the selected sources in one call", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "GET /sources": { sources: GRADED },
      "PUT /sources/grades": { sources: [] },
    })
    renderPage(<><SourcesPage /><Toaster /></>)
    await user.click(await screen.findByRole("checkbox", { name: "Select a" }))
    await user.click(screen.getByRole("checkbox", { name: "Select b" }))
    expect(screen.getByText("2 sources selected")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Confirm detected grades" }))
    const dialog = await screen.findByRole("alertdialog")
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }))
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true))
    const put = calls.find((c) => c.method === "PUT")!
    expect(put.path).toBe("/sources/grades")
    expect(JSON.parse(String(put.init?.body))).toEqual({ grades: { a: "C", b: "O" } })
    await waitFor(() => expect(screen.queryByText("2 sources selected")).toBeNull())
    expect(screen.getByRole("checkbox", { name: "Select a" })).not.toBeChecked()
  })

  it("warns when the chosen grade is lower than the detected one", async () => {
    const user = userEvent.setup()
    mockFetch({ "GET /sources": { sources: GRADED } })
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("checkbox", { name: "Select a" }))
    await user.selectOptions(screen.getByRole("combobox"), "O")
    const dialog = await screen.findByRole("alertdialog")
    expect(within(dialog).getByText("Lower than the detected grade (Confidential)")).toBeInTheDocument()
    expect(within(dialog).getByText("a")).toBeInTheDocument()
  })

  it("disables 'Confirm detected grades' while a selected source has nothing detected", async () => {
    const user = userEvent.setup()
    mockFetch({ "GET /sources": { sources: GRADED } })
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("checkbox", { name: "Select d" }))
    expect(screen.getByRole("button", { name: "Confirm detected grades" })).toBeDisabled()
  })

  it("selects and clears everything with the header checkbox", async () => {
    const user = userEvent.setup()
    mockFetch({ "GET /sources": { sources: GRADED } })
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("checkbox", { name: "Select a" }))
    const all = screen.getByRole("checkbox", { name: "Select all sources" }) as HTMLInputElement
    expect(all.indeterminate).toBe(true)
    await user.click(all)
    expect(screen.getByText("4 sources selected")).toBeInTheDocument()
    await user.click(all)
    expect(screen.queryByText("4 sources selected")).toBeNull()
  })

  it("renders the grade in Korean", async () => {
    setLang("ko", false)
    mockFetch({ "GET /sources": { sources: GRADED } })
    renderPage(<SourcesPage />)
    expect(await screen.findByText("대외비")).toBeInTheDocument()
  })
})

describe("Source panel", () => {
  it("shows the findings of a structured source", async () => {
    const user = userEvent.setup()
    mockFetch({ "GET /sources": { sources: GRADED } })
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("button", { name: "Details of a" }))
    const panel = await screen.findByRole("dialog")
    expect(within(panel).getByText("rrn_no")).toBeInTheDocument()
    expect(within(panel).getByText("Resident registration number")).toBeInTheDocument()
    expect(within(panel).getByText("E-mail address")).toBeInTheDocument()
    expect(within(panel).getByText("weird_rule")).toBeInTheDocument()
    expect(within(panel).getByText("Checked from column names and a sample of values.")).toBeInTheDocument()
    expect(within(panel).getByRole("button", { name: "Confirm" })).toBeInTheDocument()
  })

  it("shows the findings of a documents source", async () => {
    const user = userEvent.setup()
    mockFetch({ "GET /sources": { sources: GRADED } })
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("button", { name: "Details of b" }))
    const panel = await screen.findByRole("dialog")
    expect(within(panel).getByText("policy.pdf")).toBeInTheDocument()
    expect(within(panel).getByText("Marked internal use, Person name")).toBeInTheDocument()
  })

  it("says so when nothing matched and confirms from the panel", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "GET /sources": { sources: [SRC("e", "database", grade({ detected: "O" }))] },
      "PUT /sources/grades": { sources: [] },
    })
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("button", { name: "Details of e" }))
    const panel = await screen.findByRole("dialog")
    expect(within(panel).getByText("No column or document matched a personal-data rule.")).toBeInTheDocument()
    expect(within(panel).getByText("Database sources are checked by column name only.")).toBeInTheDocument()
    await user.click(within(panel).getByRole("button", { name: "Confirm" }))
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.method === "PUT")!.init?.body))).toEqual({ grades: { e: "O" } })
  })
})

describe("A viewer", () => {
  const ME = (permissions: string[]): Me => ({
    auth: "accounts", authenticated: true, actor: "v@example.com", via: "session",
    user: { id: "u1", email: "v@example.com", name: "V", is_admin: false, created_at: "", disabled_at: null,
            last_login_at: null, has_password: true, active: true },
    is_admin: false, memberships: [], permissions: { main: permissions }, installation_permissions: [],
    magic_link_enabled: false, session_expires_at: null,
  })
  const PROJECT = (permissions: string[]) =>
    ({ id: "id-main", slug: "main", name: "Main", archived: false, permissions, role: "viewer" }) as unknown as Project
  function As({ children }: { children: ReactNode }) {
    const permissions = ["project.read", "exports.read"]
    return (
      <AuthContext.Provider value={ME(permissions)}>
        <ProjectContext.Provider value={{ slug: "main", project: PROJECT(permissions), archived: false }}>
          {children}
        </ProjectContext.Provider>
      </AuthContext.Provider>
    )
  }

  it("sees the chips but gets no checkboxes and no confirm in the panel", async () => {
    const user = userEvent.setup()
    mockFetch({ "GET /sources": { sources: GRADED } })
    renderPage(<As><SourcesPage /></As>)
    expect((await screen.findAllByText("Restricted · unconfirmed")).length).toBeGreaterThan(0)
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0)
    await user.click(screen.getByRole("button", { name: "Details of a" }))
    const panel = await screen.findByRole("dialog")
    expect(within(panel).queryByRole("combobox")).toBeNull()
    expect(within(panel).queryByRole("button", { name: "Confirm" })).toBeNull()
  })
})
