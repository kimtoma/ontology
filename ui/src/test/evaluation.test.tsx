import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"
import { Toaster } from "sonner"

import { setLang } from "@/i18n/core"
import type { EvalResult, EvalRun, EvalRunDetail, Project } from "@/lib/api"
import { AuthContext, type Me } from "@/lib/auth"
import { countDelta, ImportError, parseCsv, parseImportFile, pct, pointDelta } from "@/lib/evaluation"
import { ProjectContext } from "@/lib/project"
import EvaluationPage from "@/pages/evaluation"
import { mockFetch, renderPage } from "@/test/utils"

const bodyOf = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}"))
const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } })
const noSnapshot = () => json(404, { error: "no_snapshot", detail: "no ontology yet" })

const ITEM = (n: number, expected = "supported") => ({
  id: `evi_${n}`, claim: `Claim number ${n}`, expected, note: n === 1 ? "Article 11" : "",
  created_by: "local", created_at: "2026-12-02T00:00:00Z",
})

const METRICS = {
  total: 3, correct: 2, accuracy: 2 / 3, supported_said: 1, supported_precision: 1, supported_recall: 0.5,
  fabricated_citations: 0, errors: 0, model_calls: 2, by_expected: {}, by_verdict: {}, passed: true,
}

const run = (over: Partial<EvalRun> = {}): EvalRun => ({
  id: "evr_aaa", revision: 3, status: "succeeded", started_by: "local", started_at: "2026-12-02T01:00:00Z",
  finished_at: "2026-12-02T01:02:00Z", error: null, metrics: METRICS, done: 3, total: 3, ...over,
})

const result = (n: number, over: Partial<EvalResult> = {}): EvalResult => ({
  item_id: `evi_${n}`, claim: `Claim number ${n}`, expected: "supported", verdict: "supported", reason: "",
  citations: [{ id: "E1", quote: "The term is three years", document: "Contract rules", sha256: "ab".repeat(32) }],
  fabricated: 0, ms: 12, correct: true, previous_verdict: null, changed: false, ...over,
})

const detail = (over: Partial<EvalRunDetail> = {}): EvalRunDetail => ({
  run: run(),
  results: [
    result(1),
    result(2, { expected: "not_found", verdict: "supported", correct: false, previous_verdict: "not_found", changed: true,
                citations: [], reason: "no_match" }),
    result(3, { expected: "contradicted", verdict: "contradicted" }),
  ],
  previous_run_id: "evr_old", previous_metrics: { ...METRICS, accuracy: 0.6, fabricated_citations: 1 }, changed: 1, ...over,
})

function routes(extra: Record<string, unknown> = {}) {
  return {
    "GET /ontology": { revision: 3 },
    "GET /eval/items": { items: [ITEM(1), ITEM(2, "not_found"), ITEM(3, "contradicted")], count: 3 },
    "GET /eval/runs": { runs: [run()] },
    "GET /eval/runs/evr_aaa": detail(),
    ...extra,
  }
}

beforeEach(() => setLang("en", false))

describe("import file parsing", () => {
  it("reads a CSV with quotes, a BOM and an optional note column", () => {
    const text = '﻿claim,expected,note\r\n"The term, in years, is 3",supported,"said ""yes"""\nNo note here,NOT_FOUND\n'
    expect(parseCsv(text)).toEqual([["claim", "expected", "note"], ["The term, in years, is 3", "supported", 'said "yes"'], ["No note here", "NOT_FOUND"]])
    expect(parseImportFile(text, "set.csv")).toEqual([
      { claim: "The term, in years, is 3", expected: "supported", note: 'said "yes"' },
      { claim: "No note here", expected: "not_found", note: "" },
    ])
    expect(parseImportFile("expected,claim\nsupported,A claim\n", "x.CSV")).toEqual([{ claim: "A claim", expected: "supported", note: "" }])
  })

  it("reads a JSON list or an {items} object, and says what is wrong with a file", () => {
    const list = [{ claim: "a", expected: "supported", note: "n" }, { claim: "b", expected: "nope" }, "junk"]
    expect(parseImportFile(JSON.stringify(list), "s.json")).toEqual([
      { claim: "a", expected: "supported", note: "n" }, { claim: "b", expected: "nope", note: "" },
      { claim: "", expected: "", note: "" },
    ])
    expect(parseImportFile(JSON.stringify({ items: [list[0]] }), "s.json")).toHaveLength(1)
    const code = (text: string, name: string) => {
      try { parseImportFile(text, name) } catch (e) { return (e as ImportError).code }
      return null
    }
    expect(code("  ", "a.json")).toBe("empty")
    expect(code("{oops", "a.json")).toBe("bad_json")
    expect(code('{"a": 1}', "a.json")).toBe("bad_shape")
    expect(code("[]", "a.json")).toBe("empty")
    expect(code("claim,note\nx,y\n", "a.csv")).toBe("bad_header")
    expect(code("claim,expected\n", "a.csv")).toBe("empty")
  })

  it("computes deltas in percentage points and counts", () => {
    expect(pointDelta(0.65, 0.6)).toBe(5)
    expect(pointDelta(0.6, 0.6)).toBeNull()
    expect(pointDelta(undefined, 0.6)).toBeNull()
    expect(countDelta(0, 2)).toBe(-2)
    expect(countDelta(2, 2)).toBeNull()
    expect(pct(2 / 3)).toBe("67%")
    expect(pct(1)).toBe("100%")
  })
})

const SAMPLE = (set: string, registered: boolean, eval_claims: number) =>
  ({ set, path: `/samples/${set}`, sources: [], registered, eval_claims })

describe("Evaluation page", () => {
  it("explains an empty set, offers the sample and says when nothing is built", async () => {
    const user = userEvent.setup()
    let loaded = false
    const { calls } = mockFetch({
      "GET /ontology": noSnapshot,
      "GET /eval/items": () => (loaded ? { items: [ITEM(1)], count: 1 } : { items: [], count: 0 }),
      "GET /eval/runs": { runs: [] },
      "GET /samples": [SAMPLE("quickstart", false, 20), SAMPLE("hanbit", true, 40)],
      "POST /eval/sample": () => { loaded = true; return { added: 40, skipped: 0, invalid: [], count: 40 } },
    })
    renderPage(<><EvaluationPage /><Toaster /></>)
    expect(await screen.findByText("Nothing to evaluate yet")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Go to Sources" })).toHaveAttribute("href", "/sources")
    expect(await screen.findByText("No claims in the set yet")).toBeInTheDocument()
    expect(screen.getByText("No runs yet")).toBeInTheDocument()
    const runButton = document.getElementById("btn-eval-run") as HTMLButtonElement
    expect(runButton).toBeDisabled()
    expect(runButton).toHaveAttribute("title", "Build the ontology first.")
    // only the sample set this project has loaded is offered, by name, and that set is what is asked for
    await user.click(await screen.findByRole("button", { name: "Load the hanbit sample claims (40)" }))
    expect(screen.queryByRole("button", { name: /quickstart/ })).toBeNull()
    await waitFor(() => expect(calls.filter((c) => c.method === "POST" && c.path === "/eval/sample")).toHaveLength(1))
    expect(JSON.parse(String(calls.find((c) => c.method === "POST" && c.path === "/eval/sample")?.init?.body)))
      .toEqual({ set: "hanbit" })
    expect(await screen.findByText("Claim number 1")).toBeInTheDocument()
  })

  it("offers no sample in a project that has no sample set loaded", async () => {
    mockFetch({
      "GET /ontology": noSnapshot, "GET /eval/items": { items: [], count: 0 }, "GET /eval/runs": { runs: [] },
      "GET /samples": [SAMPLE("quickstart", false, 20), SAMPLE("hanbit", false, 40)],
    })
    renderPage(<EvaluationPage />)
    expect(await screen.findByText("No claims in the set yet")).toBeInTheDocument()
    expect(screen.getByText(/Add claims above or import a file\./)).toBeInTheDocument()
    await waitFor(() => expect(document.getElementById("eval-add-form")).not.toBeNull())
    expect(document.getElementById("btn-eval-sample")).toBeNull()
    expect(screen.queryByText(/hanbit/i)).toBeNull()
  })

  it("names the quickstart sample where that is the one loaded, and skips a set without claims", async () => {
    mockFetch({
      "GET /ontology": noSnapshot, "GET /eval/items": { items: [], count: 0 }, "GET /eval/runs": { runs: [] },
      "GET /samples": [SAMPLE("quickstart", true, 20), SAMPLE("other", true, 0)],
    })
    renderPage(<EvaluationPage />)
    expect(await screen.findByRole("button", { name: "Load the quickstart sample claims (20)" })).toBeInTheDocument()
    expect(document.querySelectorAll("[data-eval-sample]")).toHaveLength(1)
  })

  it("asks to add claims before running a built project with an empty set", async () => {
    mockFetch({ "GET /ontology": { revision: 1 }, "GET /eval/items": { items: [], count: 0 }, "GET /eval/runs": { runs: [] } })
    renderPage(<EvaluationPage />)
    await screen.findByText("No claims in the set yet")
    expect(screen.queryByText("Nothing to evaluate yet")).toBeNull()
    expect(document.getElementById("btn-eval-run")).toHaveAttribute("title", "Add claims to the set first.")
  })

  it("shows the latest run, its deltas, the results and the citations of a row", async () => {
    const user = userEvent.setup()
    mockFetch(routes())
    renderPage(<EvaluationPage />)
    const card = await screen.findByText("Latest run")
    expect(card).toBeInTheDocument()
    await waitFor(() => expect(document.getElementById("eval-accuracy")).toHaveTextContent("67%"))
    expect(document.getElementById("eval-accuracy")).toHaveTextContent("+6.7 pts")  // 66.7 vs 60.0
    expect(document.querySelector("[data-metric=fabricated] [data-delta]")).toHaveTextContent("-1")
    expect(screen.getByText("1 changed since the previous run")).toBeInTheDocument()
    expect(screen.getByText("Revision r3")).toBeInTheDocument()
    const table = document.getElementById("eval-results")!
    expect(within(table).getAllByRole("row")).toHaveLength(4)
    const wrongRow = table.querySelector("[data-result=evi_2]") as HTMLElement
    expect(within(wrongRow).getByText("Changed: was Not found")).toBeInTheDocument()
    expect(within(wrongRow).getByRole("img", { name: "Wrong" })).toBeInTheDocument()
    await user.click(within(table).getByRole("button", { name: /Show details: Claim number 1/ }))
    const open = table.querySelector("[data-detail=evi_1]") as HTMLElement
    expect(within(open).getByText("The term is three years")).toBeInTheDocument()
    expect(within(open).getByText("Contract rules")).toBeInTheDocument()
    expect(within(open).getByText("abababab")).toBeInTheDocument()
    await user.click(within(table).getByRole("button", { name: /Show details: Claim number 2/ }))
    expect(within(table.querySelector("[data-detail=evi_2]") as HTMLElement).getByText("No concept matches the claim.")).toBeInTheDocument()
    expect(within(table.querySelector("[data-detail=evi_2]") as HTMLElement).getByText("No citations")).toBeInTheDocument()
  })

  it("filters the results to the wrong and the changed ones", async () => {
    const user = userEvent.setup()
    const d = detail({
      results: [result(1), result(2, { correct: false, verdict: "not_found", changed: true, previous_verdict: "supported" }),
                result(3, { correct: false, verdict: "stale" })],
      changed: 1,
    })
    mockFetch(routes({ "GET /eval/runs/evr_aaa": d }))
    renderPage(<EvaluationPage />)
    const table = await waitFor(() => {
      const el = document.getElementById("eval-results")
      expect(el).not.toBeNull()
      return el!
    })
    const shown = () => [...table.querySelectorAll("[data-result]")].map((r) => r.getAttribute("data-result"))
    expect(shown()).toEqual(["evi_1", "evi_2", "evi_3"])
    // a wrong row links its claim to the workbench's Verify mode; a right one does not
    expect(table.querySelector("[data-result=evi_1] [data-verify-link]")).toBeNull()
    const verify = within(table.querySelector<HTMLElement>("[data-result=evi_2]")!).getByRole("link", { name: "Verify in the workbench: Claim number 2" })
    expect(verify).toHaveTextContent("Verify")
    expect(verify).toHaveAttribute("href", "/playground?mode=verify&q=Claim%20number%202")
    expect(table.querySelectorAll("[data-verify-link]")).toHaveLength(2)
    expect(within(table).getByRole("button", { name: "Wrong (2)" })).toBeInTheDocument()
    await user.click(within(table).getByRole("button", { name: "Wrong (2)" }))
    expect(shown()).toEqual(["evi_2", "evi_3"])
    await user.click(within(table).getByRole("button", { name: "Changed (1)" }))
    expect(shown()).toEqual(["evi_2"])
    expect(within(table).getByRole("button", { name: "Changed (1)" })).toHaveAttribute("aria-pressed", "true")
    await user.click(within(table).getByRole("button", { name: "All (3)" }))
    expect(shown()).toHaveLength(3)
  })

  it("shows progress while a run goes, polls it and can cancel it", async () => {
    const user = userEvent.setup()
    let polls = 0
    const live = run({ status: "running", done: 3, total: 10, finished_at: null, metrics: {} })
    const { calls } = mockFetch(routes({
      "GET /eval/runs": { runs: [live] },
      "GET /eval/runs/evr_aaa": () => { polls++; return detail({ run: live, results: [result(1)], previous_run_id: null, previous_metrics: null, changed: 0 }) },
      "POST /eval/runs/evr_aaa/cancel": { run: { ...live, status: "running" } },
    }))
    renderPage(<EvaluationPage />)
    const bar = await screen.findByRole("progressbar")
    expect(bar).toHaveAttribute("aria-valuenow", "3")
    expect(bar).toHaveAttribute("aria-valuemax", "10")
    expect(screen.getByText("3 of 10 claims checked")).toBeInTheDocument()
    expect(document.getElementById("btn-eval-run")).toBeDisabled()
    expect(document.getElementById("btn-eval-run")).toHaveAttribute("title", "A run is already going.")
    await user.click(screen.getByRole("button", { name: "Cancel" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/eval/runs/evr_aaa/cancel")).toBe(true))
    expect(polls).toBeGreaterThan(0)
  })

  it("starts a run", async () => {
    const user = userEvent.setup()
    const started = run({ id: "evr_new", status: "running", done: 0, total: 3, finished_at: null, metrics: {} })
    let runs = [run()]
    const { calls } = mockFetch(routes({
      "GET /eval/runs": () => ({ runs }),
      "POST /eval/runs": () => { runs = [started, ...runs]; return { run: started } },
      "GET /eval/runs/evr_new": detail({ run: started, results: [], previous_run_id: "evr_aaa", previous_metrics: METRICS, changed: 0 }),
    }))
    renderPage(<><EvaluationPage /><Toaster /></>)
    await screen.findByText("Latest run")
    const button = document.getElementById("btn-eval-run") as HTMLButtonElement
    await waitFor(() => expect(button).toBeEnabled())
    await user.click(button)
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/eval/runs")).toBe(true))
    expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "0")
    expect(screen.getByText("Results appear here as the claims are checked.")).toBeInTheDocument()
  })

  it("lists the runs and shows the one picked", async () => {
    const user = userEvent.setup()
    const old = run({ id: "evr_old", revision: 2, metrics: { ...METRICS, accuracy: 0.6 } })
    mockFetch(routes({
      "GET /eval/runs": { runs: [run(), old] },
      "GET /eval/runs/evr_old": detail({ run: old, previous_run_id: null, previous_metrics: null, changed: 0,
                                         results: [result(1)] }),
    }))
    renderPage(<EvaluationPage />)
    const history = await screen.findByRole("list", { name: "Evaluation runs" })
    expect(within(history).getAllByRole("button")).toHaveLength(2)
    await user.click(within(history).getByRole("button", { name: /r2/ }))
    await waitFor(() => expect(document.getElementById("eval-accuracy")).toHaveTextContent("60%"))
    expect(history.querySelector("[data-run=evr_old]")).toHaveAttribute("aria-current", "true")
    expect(document.querySelectorAll("#eval-results [data-result]")).toHaveLength(1)
    expect(screen.queryByText("Latest run")).toBeNull()
  })

  it("adds a claim, deletes one and reports a duplicate", async () => {
    const user = userEvent.setup()
    let dup = false
    const { calls } = mockFetch(routes({
      "POST /eval/items": () => (dup ? json(409, { error: "duplicate_claim", detail: "x" }) : ITEM(9)),
      "DELETE /eval/items/evi_1": { deleted: "evi_1" },
    }))
    renderPage(<><EvaluationPage /><Toaster /></>)
    await screen.findByText("Claim number 1")
    await user.type(screen.getByLabelText("Claim"), "The term is three years")
    await user.selectOptions(screen.getByLabelText("Expected answer"), "contradicted")
    await user.type(screen.getByLabelText("Note (optional)"), "why")
    expect(screen.getByText("23/500")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Add" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/eval/items")).toBe(true))
    const post = calls.find((c) => c.method === "POST" && c.path === "/eval/items")!
    expect(bodyOf(post.init)).toEqual({ claim: "The term is three years", expected: "contradicted", note: "why" })
    expect(await screen.findByText("Claim added")).toBeInTheDocument()
    expect(screen.getByLabelText("Claim")).toHaveValue("")
    dup = true
    await user.type(screen.getByLabelText("Claim"), "again")
    await user.click(screen.getByRole("button", { name: "Add" }))
    expect(await screen.findByText("That claim is already in the set.")).toBeInTheDocument()
    // deleting asks first: Cancel sends nothing
    await user.click(screen.getByRole("button", { name: "Delete claim: Claim number 1" }))
    let dialog = await screen.findByRole("alertdialog", { name: "Delete this claim?" })
    expect(within(dialog).getByText("Claim number 1")).toBeInTheDocument()
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }))
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
    expect(calls.some((c) => c.method === "DELETE")).toBe(false)
    await user.click(screen.getByRole("button", { name: "Delete claim: Claim number 1" }))
    dialog = await screen.findByRole("alertdialog", { name: "Delete this claim?" })
    await user.click(within(dialog).getByRole("button", { name: "Delete" }))
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/eval/items/evi_1")).toBe(true))
    expect(await screen.findByText("Claim deleted")).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
    // the delete column is named for what it holds
    expect(within(document.getElementById("eval-items")!).getByRole("columnheader", { name: "Actions" })).toBeInTheDocument()
  })

  it("imports a CSV and a JSON file in one call each and reports the outcome", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes({
      "POST /eval/items/import": () => ({ added: 1, skipped: 0, invalid: [{ index: 1, detail: "expected must be one of x" }], count: 4 }),
    }))
    renderPage(<><EvaluationPage /><Toaster /></>)
    await screen.findByText("Claim number 1")
    const input = document.getElementById("eval-import-file") as HTMLInputElement
    const csv = new File(['claim,expected,note\nOne,supported,a\nTwo,bogus,b\n'], "set.csv", { type: "text/csv" })
    await user.upload(input, csv)
    await waitFor(() => expect(calls.filter((c) => c.path === "/eval/items/import")).toHaveLength(1))
    expect(bodyOf(calls.find((c) => c.path === "/eval/items/import")!.init)).toEqual({
      items: [{ claim: "One", expected: "supported", note: "a" }, { claim: "Two", expected: "bogus", note: "b" }],
    })
    const report = await screen.findByText("Added 1, skipped 0 duplicates, 1 invalid")
    expect(report).toBeInTheDocument()
    expect(screen.getByText("Row 2: expected must be one of x")).toBeInTheDocument()
    await user.upload(input, new File(['[{"claim":"Three","expected":"not_found"}]'], "set.json", { type: "application/json" }))
    await waitFor(() => expect(calls.filter((c) => c.path === "/eval/items/import")).toHaveLength(2))
    await user.upload(input, new File(["not json"], "bad.json", { type: "application/json" }))
    expect(await screen.findByText("The file is not valid JSON.")).toBeInTheDocument()
    expect(calls.filter((c) => c.path === "/eval/items/import")).toHaveLength(2)
  })

  it("answers in Korean", async () => {
    setLang("ko", false)
    mockFetch(routes())
    renderPage(<EvaluationPage />)
    expect(await screen.findByRole("heading", { name: "평가" })).toBeInTheDocument()
    expect(await screen.findByText("최근 실행")).toBeInTheDocument()
    await waitFor(() => expect(screen.getAllByText("뒷받침됨").length).toBeGreaterThan(0))
    expect(screen.getByRole("button", { name: "평가 실행" })).toBeInTheDocument()
  })
})

describe("Evaluation page permissions", () => {
  const PROJECT = (permissions: string[], archived = false) => ({
    id: "id-main", slug: "main", name: "Main", archived, permissions, role: "viewer",
  }) as unknown as Project

  const ME = (permissions: string[]): Me => ({
    auth: "accounts", authenticated: true, actor: "kim@example.com", via: "session",
    user: { id: "u1", email: "kim@example.com", name: "Kim", is_admin: false, created_at: "", disabled_at: null,
            last_login_at: null, has_password: true, active: true },
    is_admin: false, memberships: [], permissions: { main: permissions }, installation_permissions: [],
    magic_link_enabled: false, session_expires_at: null,
  })

  function As({ permissions, archived = false, children }: { permissions: string[]; archived?: boolean; children: ReactNode }) {
    return (
      <AuthContext.Provider value={ME(permissions)}>
        <ProjectContext.Provider value={{ slug: "main", project: PROJECT(permissions, archived), archived }}>
          {children}
        </ProjectContext.Provider>
      </AuthContext.Provider>
    )
  }

  const VIEWER = ["project.read", "exports.read", "playground.ask"]

  it("lets a viewer read everything but hides the add, import, delete and run controls", async () => {
    mockFetch(routes())
    renderPage(<As permissions={VIEWER}><EvaluationPage /></As>)
    await screen.findByText("Claim number 1")
    expect(await screen.findByRole("note")).toHaveTextContent("Your role")
    expect(document.getElementById("eval-results")).not.toBeNull()
    for (const id of ["btn-eval-run", "btn-eval-import", "eval-add-form", "btn-eval-sample", "btn-eval-cancel"]) {
      expect(document.getElementById(id), id).toBeNull()
    }
    expect(screen.queryByRole("button", { name: /Delete claim/ })).toBeNull()
  })

  it("shows the controls to someone who may manage the playground", async () => {
    mockFetch(routes())
    renderPage(<As permissions={[...VIEWER, "playground.manage"]}><EvaluationPage /></As>)
    await screen.findByText("Claim number 1")
    for (const id of ["btn-eval-run", "btn-eval-import", "eval-add-form"]) expect(document.getElementById(id), id).not.toBeNull()
    expect(screen.getByRole("button", { name: "Delete claim: Claim number 1" })).toBeInTheDocument()
    expect(screen.queryByRole("note")).toBeNull()
  })

  it("is read-only in an archived project", async () => {
    mockFetch(routes())
    renderPage(<As permissions={[...VIEWER, "playground.manage"]} archived><EvaluationPage /></As>)
    await screen.findByText("Claim number 1")
    for (const id of ["btn-eval-run", "btn-eval-import", "eval-add-form"]) expect(document.getElementById(id), id).toBeNull()
  })
})
