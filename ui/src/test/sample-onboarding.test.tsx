import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { Toaster } from "sonner"

import { NewProjectDialog } from "@/components/project-dialogs"
import { SampleOnboarding } from "@/components/sample-onboarding"
import { setLang } from "@/i18n/core"
import type { Run, Step } from "@/lib/api"
import {
  currentStage, getTryPending, getTryRun, setTryRun, stageOfStep, stageStates,
} from "@/lib/sample-try"
import HomePage from "@/pages/home"
import FORMATS from "@/test/fixtures/formats.json"
import { mockFetch, renderPage } from "@/test/utils"

class FakeEventSource {
  static CLOSED = 2
  readyState = 0
  onopen = null
  onerror = null
  addEventListener() {}
  close() {}
}

beforeEach(() => vi.stubGlobal("EventSource", FakeEventSource))

const STATUS = {
  status: "ok", version: "0.2.0", kordoc_available: true, ocr_ready: false, vision_model: null,
  formats: FORMATS, service_url: "http://127.0.0.1:7860",
  providers: {
    chat_provider: "claude", chat_model: "claude-sonnet-5-5", embed_provider: "ollama", embed_model: "bge-m3",
    openai_base_url: "",
    chat: { name: "claude", model: "claude-sonnet-5-5", available: true, logged_in: true, detail: "ok", remedy: "", last_test: null },
    embed: { name: "ollama", model: "bge-m3" },
  },
  checks: { backend: { status: "ok", detail: "" }, postgres: { status: "ok", detail: "" } },
  doctor: "uv run onto doctor", upload_max_mb: 200,
}
const noSnapshot = () => new Response(JSON.stringify({ error: "no_snapshot", detail: "no ontology yet" }),
                                      { status: 404, headers: { "content-type": "application/json" } })
const RUN_ID = "20260101T000000Z-abcdef"
const step = (name: string, status: Step["status"]): Step =>
  ({ name, status, started_at: "2026-01-01T00:00:00Z", finished_at: status === "running" ? null : "2026-01-01T00:00:10Z", detail: {} })
const run = (status: Run["status"], steps: Step[], extra: Partial<Run> = {}): Run => ({
  id: RUN_ID, kind: "build", source: null, status, started_at: new Date(Date.now() - 65_000).toISOString(),
  finished_at: status === "running" ? null : new Date().toISOString(), error: null, params: {}, managed: true,
  steps, progress: {}, ...extra,
})
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } })

function emptyProject(runs: Run[] = [], extra: Record<string, unknown> = {}) {
  return mockFetch({
    "GET /status": STATUS, "GET /sources": { sources: [] }, "GET /ontology": noSnapshot,
    "GET /runs": () => ({ runs }), "GET /exports": { exports: [] }, "GET /samples": [], ...extra,
  })
}

describe("sample build stages", () => {
  it("maps build step names to friendly stages", () => {
    expect(stageOfStep("structured:quick:load")).toBe("tables")
    expect(stageOfStep("structured:quick:ingest")).toBe("tables")
    expect(stageOfStep("structured:quick:compile")).toBe("understand")
    expect(stageOfStep("documents:quick-docs:read")).toBe("read")
    expect(stageOfStep("documents:quick-docs:extract")).toBe("concepts")
    expect(stageOfStep("documents:quick-docs:consolidate")).toBe("merge")
    expect(stageOfStep("align:quick-docs")).toBe("link")
    expect(stageOfStep("merge")).toBe("save")
    expect(stageOfStep("snapshot")).toBe("save")
    expect(stageOfStep("chunk:abc")).toBeNull()
  })

  it("marks earlier stages done, the furthest active, the rest pending", () => {
    const r = run("running", [
      step("structured:quick:load", "succeeded"), step("structured:quick:compile", "succeeded"),
      step("documents:quick-docs:read", "succeeded"), step("documents:quick-docs:extract", "running"),
    ])
    expect(stageStates(r).map((s) => s.state)).toEqual(["done", "done", "done", "active", "pending", "pending", "pending"])
    expect(currentStage(r)).toBe("concepts")
    expect(currentStage(run("succeeded", []))).toBeNull()
    expect(stageStates(run("failed", [step("structured:quick:load", "failed")]))[0].state).toBe("failed")
    expect(currentStage(undefined)).toBe("tables")
  })

  it("advances with the real step list: pre-registered pending steps do not count as started", () => {
    const NAMES = [
      "structured:quick:load", "structured:quick:register", "structured:quick:ingest", "structured:quick:compile",
      "documents:quick-docs:read", "documents:quick-docs:extract", "documents:quick-docs:consolidate",
      "align:quick-docs", "merge", "snapshot",
    ]
    const at = (done: number, running?: number): Step[] => NAMES.map((n, i) => {
      const status: Step["status"] = i < done ? "succeeded" : i === running ? "running" : "pending"
      return { name: n, status, started_at: status === "pending" ? null : "2026-01-01T00:00:00Z",
               finished_at: status === "succeeded" ? "2026-01-01T00:00:10Z" : null, detail: {} }
    })
    const states = (steps: Step[], status: Run["status"] = "running") => stageStates(run(status, steps)).map((s) => s.state)
    // everything registered, nothing started: all pending (the old logic marked six stages done)
    expect(states(at(0))).toEqual(["pending", "pending", "pending", "pending", "pending", "pending", "pending"])
    expect(currentStage(run("running", at(0)))).toBe("tables")
    // loading tables: load done, register running -> tables active
    expect(states(at(1, 1))).toEqual(["active", "pending", "pending", "pending", "pending", "pending", "pending"])
    // between two steps of the same stage (ingest not started yet) the stage stays active
    expect(states(at(2))).toEqual(["active", "pending", "pending", "pending", "pending", "pending", "pending"])
    expect(states(at(3, 3))).toEqual(["done", "active", "pending", "pending", "pending", "pending", "pending"])
    expect(states(at(5, 5))).toEqual(["done", "done", "done", "active", "pending", "pending", "pending"])
    expect(states(at(7, 7))).toEqual(["done", "done", "done", "done", "done", "active", "pending"])
    expect(states(at(8, 8))).toEqual(["done", "done", "done", "done", "done", "done", "active"])
    expect(states(at(10), "succeeded")).toEqual(Array(7).fill("done"))
    expect(currentStage(run("running", at(5, 5)))).toBe("concepts")
    // a failure marks its own stage failed and leaves later ones pending
    const failed = at(5, 5).map((s, i) => (i === 5 ? { ...s, status: "failed" as const } : s))
    expect(states(failed, "failed")).toEqual(["done", "done", "done", "failed", "pending", "pending", "pending"])
    // a stage with no steps (no documents source) is done once a later stage has started
    const noDocs = at(4, 7).filter((s) => !s.name.startsWith("documents:"))
    expect(states(noDocs)).toEqual(["done", "done", "done", "done", "done", "active", "pending"])
  })
})

describe("Try with sample data", () => {
  it("offers one primary card on an empty project and starts the sample", async () => {
    const user = userEvent.setup()
    const { calls } = emptyProject([], {
      "POST /samples/try": () => json({ run_id: RUN_ID, set: "quickstart", sources: [], eval: { added: 20, skipped: 0 } }, 202),
    })
    renderPage(<HomePage />)
    const card = await screen.findByRole("heading", { name: "Try with sample data" })
    expect(card).toBeInTheDocument()
    expect(document.getElementById("try-time")).toHaveTextContent("about 2 minutes")
    expect(document.getElementById("try-own")).toHaveAttribute("href", expect.stringContaining("/sources"))
    await user.click(document.getElementById("btn-try-sample")!)
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/samples/try")).toBe(true))
    const post = calls.find((c) => c.path === "/samples/try")!
    expect(JSON.parse(String(post.init!.body))).toEqual({ set: "quickstart" })
    expect(getTryRun("default")).toBe(RUN_ID)
    expect(await screen.findByText("Building the sample ontology")).toBeInTheDocument()
  })

  it("shows friendly stages and the elapsed time while the build runs", async () => {
    setTryRun("default", RUN_ID)
    emptyProject([run("running", [
      step("structured:quick:load", "succeeded"), step("structured:quick:compile", "running"),
    ])])
    renderPage(<SampleOnboarding empty={false} />)
    await screen.findByText("Building the sample ontology")
    await waitFor(() => expect(document.querySelector("[data-stage=understand]")).toHaveAttribute("data-state", "active"))
    expect(document.querySelector("[data-stage=tables]")).toHaveAttribute("data-state", "done")
    expect(document.querySelector("[data-stage=save]")).toHaveAttribute("data-state", "pending")
    expect(screen.getByText("Understanding tables", { selector: "span.font-medium" })).toBeInTheDocument()
    expect(document.getElementById("try-now")).toHaveTextContent("Now: Understanding tables")
    expect(document.getElementById("try-elapsed")).toHaveTextContent(/so far/)
  })

  it("ends in a ready card with three next actions and an honest note", async () => {
    const user = userEvent.setup()
    setTryRun("default", RUN_ID)
    emptyProject([run("succeeded", [step("snapshot", "succeeded")])])
    renderPage(<SampleOnboarding empty={false} />)
    await screen.findByText("Your sample ontology is ready")
    const ask = document.getElementById("try-ask") as HTMLAnchorElement
    expect(ask.getAttribute("href")).toContain("/playground?q=")
    expect(decodeURIComponent(ask.getAttribute("href")!)).toContain("Who approves a contract")
    expect(document.getElementById("try-eval")).toHaveAttribute("href", expect.stringContaining("/eval"))
    expect(document.getElementById("try-explore")).toHaveAttribute("href", expect.stringContaining("/ontology"))
    expect(document.getElementById("try-note")).toHaveTextContent("recorded model answers")
    await user.click(document.getElementById("btn-try-dismiss")!)
    expect(screen.queryByText("Your sample ontology is ready")).toBeNull()
  })

  it("says so when the build failed, and offers the run", async () => {
    setTryRun("default", RUN_ID)
    emptyProject([run("failed", [step("structured:quick:load", "failed")], { error: "boom" })])
    renderPage(<SampleOnboarding empty={false} />)
    expect(await screen.findByText("The sample build did not finish")).toBeInTheDocument()
    expect(screen.getByText("boom")).toBeInTheDocument()
    expect(document.getElementById("btn-try-open-run")).toBeInTheDocument()
  })

  it("shows the server's reason when the sample cannot start", async () => {
    const user = userEvent.setup()
    emptyProject([], {
      "POST /samples/try": () => json({ error: "provider_not_ready", detail: "not logged in", remedy: "claude auth login" }, 409),
    })
    renderPage(<><HomePage /><Toaster /></>)
    await user.click(await screen.findByRole("button", { name: /Try with sample data/ }))
    expect((await screen.findAllByText("not logged in")).length).toBeGreaterThan(0)
    expect(getTryRun("default")).toBeNull()
    expect(document.getElementById("try-card")).toBeInTheDocument()  // can try again
  })

  it("is hidden when the project already has sources", async () => {
    emptyProject([], { "GET /sources": { sources: [{ name: "a", kind: "files", locator: "x", database: null, built: false,
                                                      uploaded: false, created_at: "2026-01-01T00:00:00Z", last_run: null, active_run: null }] } })
    renderPage(<HomePage />)
    await screen.findByText("Models connected")
    await waitFor(() => expect(document.getElementById("sources-count")).toBeInTheDocument())
    expect(document.getElementById("try-card")).toBeNull()
  })

  it("starts once on its own when the new-project dialog asked for it", async () => {
    localStorage.setItem("ontology.try.pending.default", "1")
    const { calls } = emptyProject([], {
      "POST /samples/try": () => json({ run_id: RUN_ID, set: "quickstart", sources: [], eval: { added: 20, skipped: 0 } }, 202),
    })
    renderPage(<HomePage />)
    await waitFor(() => expect(calls.filter((c) => c.path === "/samples/try")).toHaveLength(1))
    expect(getTryPending("default")).toBe(false)
  })

  it("speaks Korean", async () => {
    setLang("ko", false)
    emptyProject()
    renderPage(<SampleOnboarding empty />)
    expect(await screen.findByRole("heading", { name: "샘플 데이터로 바로 해 보기" })).toBeInTheDocument()
    expect(document.getElementById("try-time")).toHaveTextContent("약 2분")
    expect(screen.getByRole("link", { name: /내 데이터 쓰기/ })).toBeInTheDocument()
  })
})

describe("New project dialog", () => {
  const open = () => {
    const calls = mockFetch({
      "GET /projects": { projects: [], default: "main" },
      "POST /projects": (_u: string, init?: RequestInit) => {
        const b = JSON.parse(String(init!.body))
        return json({ id: "i", slug: b.slug, name: b.name, description: "", created_at: "", archived_at: null, archived: false,
                      default: false, api_base: `/api/projects/${b.slug}` }, 201)
      },
    })
    renderPage(<NewProjectDialog open onOpenChange={() => {}} />)
    return calls
  }

  it("has a sample checkbox that is off by default", async () => {
    open()
    const dialog = await screen.findByRole("dialog")
    expect(within(dialog).getByLabelText("Start with sample data")).not.toBeChecked()
  })

  it("remembers the choice for the new project's home and does not send it to the API", async () => {
    const user = userEvent.setup()
    const { calls } = open()
    const dialog = await screen.findByRole("dialog")
    await user.type(within(dialog).getByLabelText("Name"), "Demo")
    await user.click(within(dialog).getByLabelText("Start with sample data"))
    await user.click(within(dialog).getByRole("button", { name: "Create project" }))
    await waitFor(() => expect(getTryPending("demo")).toBe(true))
    const post = calls.find((c) => c.method === "POST" && c.path === "/projects")!
    expect(JSON.parse(String(post.init!.body))).toEqual({ name: "Demo", slug: "demo", description: "" })
  })

  it("without the box ticked nothing is remembered", async () => {
    const user = userEvent.setup()
    open()
    const dialog = await screen.findByRole("dialog")
    await user.type(within(dialog).getByLabelText("Name"), "Plain")
    await user.click(within(dialog).getByRole("button", { name: "Create project" }))
    await waitFor(() => expect(document.querySelector("#new-project-dialog")).toBeTruthy())
    await new Promise((r) => setTimeout(r, 50))
    expect(getTryPending("plain")).toBe(false)
  })
})
