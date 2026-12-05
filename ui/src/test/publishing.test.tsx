import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"
import { Toaster } from "sonner"

import { EditProjectDialog } from "@/components/project-dialogs"
import { setLang } from "@/i18n/core"
import type { Me } from "@/lib/auth"
import { AuthContext } from "@/lib/auth"
import type { Project, PublishState, RevisionEntry } from "@/lib/api"
import { ProjectContext } from "@/lib/project"
import HomePage from "@/pages/home"
import OntologyPage from "@/pages/ontology"
import { mockFetch, renderPage } from "@/test/utils"

const PROJECT = (extra: Partial<Project> = {}, permissions?: string[]) =>
  ({ id: "id-main", slug: "main", name: "Main", description: "", archived: false, default: true,
     latest_revision: 7, permissions, role: "owner", ...extra }) as unknown as Project

const ON = { publish_approval: true, published_revision: 5, candidate_revision: 7 }

function In({ project, children, me }: { project: Project; children: ReactNode; me?: Me }) {
  const body = (
    <ProjectContext.Provider value={{ slug: "main", project, archived: false }}>
      {children}<Toaster />
    </ProjectContext.Provider>
  )
  return me ? <AuthContext.Provider value={me}>{body}</AuthContext.Provider> : body
}

const ME = (permissions: string[]): Me => ({
  auth: "accounts", authenticated: true, actor: "b@example.com", via: "session",
  user: { id: "u2", email: "b@example.com", name: "B", is_admin: false, created_at: "", disabled_at: null,
          last_login_at: null, has_password: true, active: true },
  is_admin: false, memberships: [], permissions: { main: permissions }, installation_permissions: [],
  magic_link_enabled: false, session_expires_at: null,
})

const SUMMARY = (revision: number) => ({
  revision, created_at: "2026-12-01T10:00:00Z", run_id: "r", workspace: "main", base_iri: "http://x/",
  sources: [], counts: {}, alignment: {},
})
const CONCEPTS = { items: [], total: 0, pages: 1, page: 1 }
const rows = (on: boolean): RevisionEntry[] => [
  { revision: 7, created_at: "2026-12-03T10:00:00Z", run_id: "a", run_kind: "build", counts: {}, sources: [],
    ...(on ? { published: false, candidate: true, was_published: false, created_by: "a@example.com" } : {}) },
  { revision: 6, created_at: "2026-12-02T10:00:00Z", run_id: "b", run_kind: "apply", counts: {}, sources: [],
    ...(on ? { published: false, candidate: true, was_published: false, created_by: "a@example.com" } : {}) },
  { revision: 5, created_at: "2026-12-01T10:00:00Z", run_id: "c", run_kind: "build", counts: {}, sources: [],
    ...(on ? { published: true, candidate: false, was_published: true, created_by: "b@example.com" } : {}) },
  { revision: 4, created_at: "2026-11-30T10:00:00Z", run_id: "d", run_kind: "build", counts: {}, sources: [],
    ...(on ? { published: false, candidate: false, was_published: true, created_by: "b@example.com" } : {}) },
]

const STATE = (extra: Partial<PublishState> = {}): PublishState => ({
  approval: true, published_revision: 5, latest_revision: 7,
  candidate: { revision: 7, created_by: "a@example.com", created_at: "2026-12-03T10:00:00Z", base_revision: 5 },
  creators: [{ revision: 6, name: "a@example.com" }, { revision: 7, name: "a@example.com" }],
  can_publish: true, publish_refusal: null, can_enable: false, enable_refusal: "already_on",
  can_disable: true, disable_refusal: null, restorable: [],
  evaluation: {
    no_items: false,
    candidate: { succeeded: { run_id: "e1", finished_at: "x", total: 10, correct: 8, accuracy: 0.82,
                              supported_precision: 1, fabricated_citations: 0, passed: true }, running: null },
    published: { succeeded: { run_id: "e0", finished_at: "x", total: 10, correct: 8, accuracy: 0.79,
                              supported_precision: 1, fabricated_citations: 0, passed: true }, running: null },
  },
  warnings: [], ...extra,
})

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } })

function routes(state: PublishState | null, extra: Record<string, unknown> = {}) {
  return {
    "GET /ontology": SUMMARY(state?.published_revision ?? 7),
    "GET /concepts": CONCEPTS,
    "GET /ontology/revisions": { revisions: rows(!!state) },
    ...(state ? { "GET /ontology/publish": state } : {}),
    ...extra,
  }
}

describe("publish approval off", () => {
  it("shows none of the new elements and never asks for the publish state", async () => {
    const { calls } = mockFetch(routes(null))
    renderPage(<In project={PROJECT()}><OntologyPage /></In>)
    await screen.findByText("Revision 7")
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Revision" })).toHaveTextContent("r7 (latest)"))
    expect(document.getElementById("publish-banner")).toBeNull()
    expect(document.getElementById("old-revision")).toBeNull()
    expect(calls.some((c) => c.path === "/ontology/publish")).toBe(false)
  })
})

describe("revision select", () => {
  it("opens the published revision and marks published and candidates", async () => {
    const user = userEvent.setup()
    mockFetch(routes(STATE()))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    await screen.findByText("Revision 5")
    const select = screen.getByRole("combobox", { name: "Revision" })
    expect(select).toHaveTextContent("r5 (published)")
    await user.click(select)
    const list = await screen.findByRole("listbox")
    expect(list.querySelector("[data-revision='5']")).toHaveTextContent("r5 (published)")
    expect(list.querySelector("[data-revision='7']")).toHaveTextContent(/· candidate$/)
    expect(list.querySelector("[data-revision='6']")).toHaveTextContent(/· candidate$/)
    // below the published one and published before: neither candidate nor current
    expect(list.querySelector("[data-revision='4']")).toHaveTextContent(/was published$/)
    expect(list.querySelector("[data-revision='4']")).not.toHaveTextContent(/candidate/)
  })
})

describe("candidate banner", () => {
  it("shows the candidate, its creators, the changes link and both scores", async () => {
    mockFetch(routes(STATE()))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    const banner = await screen.findByRole("region", { name: "Candidate waiting to be published" })
    expect(banner).toHaveTextContent("Candidate r7")
    expect(banner).toHaveTextContent("made by a@example.com")
    expect(within(banner).getByRole("link", { name: "See changes against published r5" }))
      .toHaveAttribute("href", expect.stringContaining("/ontology?revision=7&changed=1&from=5"))
    expect(within(banner).getByText("Evaluation: candidate 82% · published 79%")).toBeInTheDocument()
    expect(within(banner).queryByRole("button", { name: "Run evaluation" })).toBeNull()
  })

  it("says evaluating with progress while a run is active and offers no run then", async () => {
    const running = { succeeded: null, running: { run_id: "e2", done: 2, total: 10 } }
    mockFetch(routes(STATE({ evaluation: { no_items: false, candidate: running, published: null } })))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    expect(await screen.findByText("Evaluation: candidate evaluating 2/10 · published not run")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Run evaluation" })).toBeNull()
  })

  it("offers no run while the published revision is being evaluated", async () => {
    const running = { succeeded: null, running: { run_id: "e2", done: null, total: null } }
    mockFetch(routes(STATE({ evaluation: { no_items: false, candidate: null, published: running } })))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    expect(await screen.findByText("Evaluation: candidate not run · published evaluating…")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Run evaluation" })).toBeNull()
  })

  it("starts the evaluation of the candidate when it has none", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes(STATE({ evaluation: { no_items: false, candidate: null, published: null } }),
                                       { "POST /eval/runs": { run: { id: "e3" } } }))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    await user.click(await screen.findByRole("button", { name: "Run evaluation" }))
    const post = calls.find((c) => c.method === "POST" && c.path === "/eval/runs")!
    expect(JSON.parse(String(post.init?.body))).toEqual({ revision: 7 })
  })

  it("says there are no evaluation questions", async () => {
    mockFetch(routes(STATE({ evaluation: { no_items: true, candidate: null, published: null } })))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    expect(await screen.findByText("No evaluation questions")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Run evaluation" })).toBeNull()
  })

  it("disables Publish with the reason and the creators for an own candidate", async () => {
    mockFetch(routes(STATE({ can_publish: false, publish_refusal: "own_candidate" })))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    const button = await screen.findByRole("button", { name: "Publish r7" })
    // aria-disabled, not disabled: still focusable, so the linked reason is read
    expect(button).toHaveAttribute("aria-disabled", "true")
    expect(button).not.toBeDisabled()
    const reason = document.getElementById("publish-reason")!
    expect(reason).toHaveTextContent("It contains changes you made, so another owner has to publish it.")
    expect(reason).toHaveTextContent("Made by: r6 by a@example.com, r7 by a@example.com.")
    expect(reason).toHaveTextContent("Another owner who made none of these revisions can publish it, or the machine administrator from the terminal (onto ontology publish).")
    expect(button).toHaveAttribute("aria-describedby", "publish-reason")
  })

  it("disables Publish with what to do when the base changed", async () => {
    mockFetch(routes(STATE({ can_publish: false, publish_refusal: "base_changed" })))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    expect(await screen.findByRole("button", { name: "Publish r7" })).toHaveAttribute("aria-disabled", "true")
    expect(document.getElementById("publish-reason")).toHaveTextContent(/made before a restore\. Apply or build again/)
  })

  it("hides Publish for a role without the permission", async () => {
    mockFetch(routes(STATE({ can_publish: false, publish_refusal: "forbidden" })))
    const perms = ["project.read"]
    renderPage(<In project={PROJECT(ON, perms)} me={ME(perms)}><OntologyPage /></In>)
    await screen.findByText("Candidate r7")
    expect(screen.queryByRole("button", { name: "Publish r7" })).toBeNull()
    expect(document.getElementById("publish-reason")).toBeNull()
  })

  it("sends both expected values when publishing", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes(STATE(), { "POST /ontology/publish": { published_revision: 7 } }))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    await user.click(await screen.findByRole("button", { name: "Publish r7" }))
    const dialog = await screen.findByRole("alertdialog")
    await user.click(within(dialog).getByRole("button", { name: "Publish r7" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/ontology/publish")).toBe(true))
    const post = calls.find((c) => c.method === "POST" && c.path === "/ontology/publish")!
    expect(JSON.parse(String(post.init?.body))).toEqual({ expected_published: 5, expected_candidate: 7 })
  })

  it("reloads the state and says so on a conflict", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes(STATE(), {
      "POST /ontology/publish": () => json({ error: "conflict", detail: "moved" }, 409),
    }))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    await user.click(await screen.findByRole("button", { name: "Publish r7" }))
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Publish r7" }))
    expect(await screen.findByText(/changed while you were looking\. The page was reloaded/)).toBeInTheDocument()
    await waitFor(() => expect(calls.filter((c) => c.method === "GET" && c.path === "/ontology/publish").length).toBeGreaterThan(1))
  })

  it("is Korean in the Korean UI", async () => {
    setLang("ko", false)
    mockFetch(routes(STATE()))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    const banner = await screen.findByRole("region", { name: "게시를 기다리는 후보" })
    expect(banner).toHaveTextContent("후보 r7")
    expect(banner).toHaveTextContent("만든 사람 a@example.com")
    expect(within(banner).getByText("평가: 후보 82% · 게시본 79%")).toBeInTheDocument()
    expect(within(banner).getByRole("button", { name: "r7 게시" })).toBeInTheDocument()
  })
})

describe("viewing other revisions", () => {
  it("notes that a candidate is not published yet and offers no restore", async () => {
    mockFetch(routes(STATE()))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>, "/ontology?revision=7")
    await screen.findByText("You are looking at a candidate that is not published yet.")
    expect(screen.queryByRole("button", { name: "Restore this revision" })).toBeNull()
  })

  it("restores a revision that was published before, after a confirmation that names the limit", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes(STATE(), { "POST /ontology/restore": { published_revision: 4 }, "GET /ontology": SUMMARY(4) }))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>, "/ontology?revision=4")
    await screen.findByText("You are looking at revision 4, not the published one.")
    await user.click(await screen.findByRole("button", { name: "Restore this revision" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent("SQL questions and the next build keep using the latest data.")
    await user.click(within(dialog).getByRole("button", { name: "Restore this revision" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/ontology/restore")).toBe(true))
    const post = calls.find((c) => c.path === "/ontology/restore")!
    expect(JSON.parse(String(post.init?.body))).toEqual({ revision: 4 })
  })

  it("has the restore text in Korean", async () => {
    setLang("ko", false)
    const user = userEvent.setup()
    mockFetch(routes(STATE()))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>, "/ontology?revision=4")
    await user.click(await screen.findByRole("button", { name: "이 리비전으로 복원" }))
    expect(await screen.findByRole("alertdialog")).toHaveTextContent(
      "개념·관계·질문 답변·에이전트가 이 리비전으로 돌아갑니다. SQL 질문과 다음 빌드는 최신 데이터를 그대로 씁니다.")
  })
})

describe("Edit project: publish approval switch", () => {
  const open = (project: Project, publishState: PublishState, extra: Record<string, unknown> = {}) => {
    const m = mockFetch({ "GET /ontology/publish": publishState, ...extra })
    renderPage(<EditProjectDialog project={project} onClose={() => {}} />)
    return m
  }

  it("is disabled with the reason when it cannot be turned on", async () => {
    // /projects/<slug>/... is scoped by mockFetch: the route key is the page path
    mockFetch({ "GET /ontology/publish": STATE({ approval: false, can_enable: false, enable_refusal: "needs_two_owners" }) })
    renderPage(<EditProjectDialog project={PROJECT()} onClose={() => {}} />)
    const sw = await screen.findByRole("switch", { name: "Publish approval" })
    await waitFor(() => expect(document.querySelector("[data-approval-refusal=needs_two_owners]")).not.toBeNull())
    expect(sw).toBeDisabled()
    expect(sw).toHaveAttribute("aria-describedby", "edit-project-approval-hint edit-project-approval-reason")
    expect(screen.getByText("Needs at least two owners (admins count as owners).")).toBeInTheDocument()
    expect(screen.getByText("When on, new revisions stay candidates until another owner publishes them.")).toBeInTheDocument()
  })

  it("turns approval on through the existing update with only that field", async () => {
    const user = userEvent.setup()
    const { calls } = open(PROJECT(), STATE({ approval: false, can_enable: true, enable_refusal: null }),
                           { "PATCH /projects/main": PROJECT(ON) })
    const sw = await screen.findByRole("switch", { name: "Publish approval" })
    await waitFor(() => expect(sw).toBeEnabled())
    await user.click(sw)
    await user.click(screen.getByRole("button", { name: "Save" }))
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.method === "PATCH")!.init?.body))).toEqual({ publish_approval: true })
  })

  it("asks before turning it off and names the candidate that goes live", async () => {
    const user = userEvent.setup()
    const { calls } = open(PROJECT(ON), STATE(), { "PATCH /projects/main": PROJECT() })
    const sw = await screen.findByRole("switch", { name: "Publish approval" })
    expect(sw).toBeChecked()
    await user.click(sw)
    await user.click(screen.getByRole("button", { name: "Save" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent("Candidate r7 goes live right away.")
    expect(calls.some((c) => c.method === "PATCH")).toBe(false)
    await user.click(within(dialog).getByRole("button", { name: "Turn off" }))
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.method === "PATCH")!.init?.body))).toEqual({ publish_approval: false })
  })
})

describe("final-review fixes", () => {
  const open = (project: Project, publishState: PublishState) => {
    mockFetch({ "GET /ontology/publish": publishState })
    renderPage(<EditProjectDialog project={project} onClose={() => {}} />)
  }

  it("does not let the creator of an unpublished revision switch approval off", async () => {
    open(PROJECT(ON), STATE({ can_disable: false, disable_refusal: "own_candidate" }))
    const sw = await screen.findByRole("switch", { name: "Publish approval" })
    await waitFor(() => expect(sw).toBeDisabled())
    expect(sw).toHaveAttribute("aria-describedby", "edit-project-approval-hint edit-project-approval-reason")
    expect(document.getElementById("edit-project-approval-reason"))
      .toHaveTextContent("You started the run of a revision that is waiting to be published")
  })

  it("tells the edit dialog about fewer than two owners without a candidate", async () => {
    open(PROJECT({ ...ON, candidate_revision: null }),
         STATE({ candidate: null, warnings: [{ code: "needs_two_owners", message: "x" }] }))
    await screen.findByRole("switch", { name: "Publish approval" })
    expect(await screen.findByText(/Fewer than two people own this project/)).toBeInTheDocument()
  })

  it("shows the owner warning next to the revision select when there is no candidate", async () => {
    mockFetch(routes(STATE({ candidate: null, creators: [], published_revision: 7, latest_revision: 7,
                             warnings: [{ code: "needs_two_owners", message: "x" }] })))
    renderPage(<In project={PROJECT({ ...ON, published_revision: 7, candidate_revision: null })}><OntologyPage /></In>)
    expect(await screen.findByText(/Fewer than two people own this project/)).toBeInTheDocument()
    expect(document.getElementById("publish-banner")).toBeNull()
  })

  it("warns when no owner may publish the candidate", async () => {
    mockFetch(routes(STATE({ can_publish: false, publish_refusal: "own_candidate",
                             warnings: [{ code: "no_eligible_publisher", message: "x" }] })))
    renderPage(<In project={PROJECT(ON)}><OntologyPage /></In>)
    await screen.findByRole("region", { name: "Candidate waiting to be published" })
    expect(document.querySelector("[data-warning=no_eligible_publisher]")).toHaveTextContent(/No owner can publish the candidate/)
  })

  it("offers a restore for a revision above the published one that was published before", async () => {
    // r6 was published, then a restore left r5 published: r6 is no candidate
    mockFetch(routes(STATE({ candidate: null, creators: [], latest_revision: 6 }), {
      "GET /ontology/revisions": { revisions: [
        { revision: 6, created_at: "2026-12-02T10:00:00Z", run_id: "b", run_kind: "apply", counts: {}, sources: [],
          published: false, candidate: false, was_published: true, created_by: "a@example.com" },
        { revision: 5, created_at: "2026-12-01T10:00:00Z", run_id: "c", run_kind: "build", counts: {}, sources: [],
          published: true, candidate: false, was_published: true, created_by: "b@example.com" },
      ] },
    }))
    renderPage(<In project={PROJECT({ ...ON, candidate_revision: null })}><OntologyPage /></In>, "/ontology?revision=6")
    await screen.findByText("You are looking at revision 6, not the published one.")
    expect(await screen.findByRole("button", { name: "Restore this revision" })).toBeInTheDocument()
    expect(document.getElementById("publish-banner")).toBeNull()
  })

  it("says nothing is published yet, with the candidate, instead of 'no build yet'", async () => {
    mockFetch({
      "GET /ontology": () => json({ error: "no_snapshot", detail: "no ontology yet" }, 404),
      "GET /concepts": () => json({ error: "no_snapshot", detail: "no ontology yet" }, 404),
      "GET /ontology/revisions": { revisions: [{ revision: 1, created_at: "2026-12-01T10:00:00Z", run_id: "a", run_kind: "build",
        counts: {}, sources: [], published: false, candidate: true, was_published: false, created_by: "a@example.com" }] },
      "GET /ontology/publish": STATE({ published_revision: null, latest_revision: 1, creators: [],
        candidate: { revision: 1, created_by: "a@example.com", created_at: "x", base_revision: null } }),
    })
    renderPage(<In project={PROJECT({ publish_approval: true, published_revision: null, candidate_revision: 1 })}><OntologyPage /></In>)
    expect(await screen.findByText("No revision is published yet")).toBeInTheDocument()
    expect(screen.getByText("Publish candidate r1 and it will appear here.")).toBeInTheDocument()
    expect(document.getElementById("publish-banner")).not.toBeNull()
    expect(document.getElementById("btn-go-build")).toBeNull()
  })

  it("says it on the home page too", async () => {
    vi.stubGlobal("EventSource", class { static CLOSED = 2; readyState = 0; addEventListener() {} close() {} })
    mockFetch({
      "GET /status": { status: "ok", version: "0", providers: { chat: { name: "claude", available: true, logged_in: true }, embed: { name: "ollama" } }, checks: {}, formats: [] },
      "GET /sources": { sources: [{ name: "s", kind: "structured", path: "/x" }] },
      "GET /ontology": () => json({ error: "no_snapshot", detail: "no ontology yet" }, 404),
      "GET /runs": { runs: [] }, "GET /exports": { exports: [] }, "GET /samples": [],
    })
    renderPage(<In project={PROJECT({ publish_approval: true, published_revision: null, candidate_revision: 1 })}><HomePage /></In>)
    const line = await screen.findByText(/No revision is published yet\./)
    expect(line).toHaveTextContent("Publish candidate r1 and it will appear here.")
  })
})
