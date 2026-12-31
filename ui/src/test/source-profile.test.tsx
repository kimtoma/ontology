import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { setLang } from "@/i18n/core"
import type { ProfileColumn, ProfileTable, Source, SourceGrade, SourceProfile } from "@/lib/api"
import SourcesPage from "@/pages/sources"
import { mockFetch, renderPage } from "@/test/utils"

const grade = (over: Partial<SourceGrade> = {}): SourceGrade => ({
  effective: "R", detected: "S", detected_at: "2026-12-03T01:00:00Z", confirmed: null, confirmed_by: null,
  confirmed_at: null, findings: {}, ...over,
})
const base = { locator: "/d", database: null, built: true, uploaded: false, created_at: "2026-12-01T00:00:00Z",
               last_run: null, active_run: null }
const SRC = (name: string, kind: string, g?: SourceGrade): Source =>
  ({ ...base, name, kind, ...(g ? { grade: g } : {}) }) as Source

const col = (name: string, over: Partial<ProfileColumn> = {}): ProfileColumn =>
  ({ name, type: "bigint", nulls: 4, distinct: 7, concepts: [], ...over })

const EMPLOYEES: ProfileTable = {
  name: "employees", rows: 40, origin: { kind: "sqlite", file: "employees.sqlite" }, derived_from: [],
  columns: [
    col("사원id", { masked: "unconfirmed" }),
    col("부서코드", {
      masked: "unconfirmed", original: "부서 코드",
      references: { table: "departments", column: "부서코드", inferred: true },
      concepts: [
        { id: "term-1", label: "Employees", kind: "term" }, { id: "concept-1", label: "직원", kind: "entity" },
        { id: "concept-2", label: "조직", kind: "entity" }, { id: "concept-3", label: "인사", kind: "entity" }],
    }),
    col("이메일", { type: "text", masked: "rule", rule: "email", grade: "C" }),
  ],
}
const SHEETS: ProfileTable = {
  name: "sales", rows: 1, origin: { kind: "sheet", file: "sales.xlsx", sheet: "2024" }, derived_from: [], columns: [col("amt")],
}
const profile = (over: Partial<SourceProfile> = {}): SourceProfile =>
  ({ source: "a", kind: "files", tables: [EMPLOYEES, SHEETS], ...over })

const SHOWN: ProfileTable = {
  ...EMPLOYEES,
  columns: [
    col("사원id", { min: 0, max: 39 }),
    col("팀", { type: "text", top: [{ value: "alpha", count: 20 }, { value: "beta", count: 20 }] }),
    col("이메일", { type: "text", masked: "rule", rule: "email", grade: "C" }),
  ],
}

async function openPanel(name = "a") {
  const user = userEvent.setup()
  renderPage(<SourcesPage />)
  await user.click(await screen.findByRole("button", { name: `Details of ${name}` }))
  return { user, panel: await screen.findByRole("dialog") }
}

afterEach(() => setLang("en"))

describe("Source profile panel", () => {
  it("asks nothing until a panel opens, and shows the columns while grades are off", async () => {
    const { calls } = mockFetch({ "GET /sources": { sources: [SRC("a", "files")] }, "GET /sources/a/profile": profile() })
    const user = userEvent.setup()
    renderPage(<SourcesPage />)
    await screen.findByText("a")
    expect(calls.some((c) => c.path.endsWith("/profile"))).toBe(false)
    // the row itself opens the panel, not only the name
    await user.click(document.querySelector("[data-source=a] td:nth-child(2)")!)
    const panel = await screen.findByRole("dialog")
    expect(await within(panel).findByText("employees")).toBeInTheDocument()
    expect(within(panel).getByText("/d")).toBeInTheDocument()  // Details: the location
    expect(within(panel).queryByRole("heading", { name: "Grade" })).toBeNull()
    expect(calls.filter((c) => c.path === "/sources/a/profile")).toHaveLength(1)
  })

  it("summarises a document source and links to its concepts (grades off)", async () => {
    const { calls } = mockFetch({ "GET /sources": { sources: [{ ...SRC("docs", "documents"), documents: 5, concepts: 85 }] } })
    const { panel } = await openPanel("docs")
    expect(within(panel).getByRole("heading", { name: "Document collection" })).toBeInTheDocument()
    expect(within(panel).getAllByText("5 documents · 85 concepts").length).toBeGreaterThan(0)
    expect(within(panel).getByRole("link", { name: /View concepts/ })).toHaveAttribute("href", "/ontology?source=docs")
    expect(calls.some((c) => c.path.endsWith("/profile"))).toBe(false)
  })

  it("lists every column with its origin line, original header, reference and masked reasons", async () => {
    mockFetch({ "GET /sources": { sources: [SRC("a", "files", grade())] }, "GET /sources/a/profile": profile() })
    const { panel } = await openPanel()
    const table = await within(panel).findByText("employees")
    const block = table.closest("[data-table]") as HTMLElement
    expect(within(block).getByText("40 rows")).toBeInTheDocument()
    expect(within(block).getByText(/Where it came from: employees\.sqlite/)).toBeInTheDocument()
    expect(within(panel).getByText(/Where it came from: sales\.xlsx · sheet "2024"/)).toBeInTheDocument()
    const row = block.querySelector("[data-column='부서코드']") as HTMLElement
    expect(within(row).getByText("부서 코드")).toBeInTheDocument()
    expect(within(row).getByText("Hidden · Grade not confirmed")).toBeInTheDocument()
    expect(within(row).getByText(/→ departments\.부서코드/)).toBeInTheDocument()
    expect(within(row).getByText("(inferred)")).toBeInTheDocument()
    expect(within(row).getByTitle("4 of 40 values are empty")).toHaveTextContent("10%")
    const mail = block.querySelector("[data-column='이메일']") as HTMLElement
    expect(within(mail).getByText("Hidden · Personal-data rule")).toBeInTheDocument()
    expect(within(mail).getByText("Email address")).toBeInTheDocument()
    expect(within(panel).getByText("Confirm the grade to see value summaries (when it is Internal or lower).")).toBeInTheDocument()
  })

  it("links up to three concepts into the ontology page and counts the rest", async () => {
    mockFetch({ "GET /sources": { sources: [SRC("a", "files", grade())] }, "GET /sources/a/profile": profile() })
    const { panel } = await openPanel()
    const row = (await within(panel).findByText("부서코드")).closest("tr") as HTMLElement
    const link = within(row).getByRole("link", { name: "직원" })
    expect(link.getAttribute("href")).toMatch(/\/ontology\?concept=concept-1$/)
    expect(within(row).queryByRole("link", { name: "인사" })).toBeNull()
    expect(within(row).getByText("+1")).toBeInTheDocument()
  })

  it("shows the grade column only for a table where a column carries a grade", async () => {
    const plain: ProfileTable = { ...SHEETS, name: "plain", columns: [col("amt")] }
    mockFetch({ "GET /sources": { sources: [SRC("a", "files", grade())] }, "GET /sources/a/profile": profile({ tables: [EMPLOYEES, plain] }) })
    const { panel } = await openPanel()
    await within(panel).findByText("employees")
    const heads = (name: string) => within(panel.querySelector(`[data-table='${name}']`) as HTMLElement).queryAllByRole("columnheader").map((h) => h.textContent)
    expect(heads("employees")).toContain("Grade")
    expect(heads("plain")).not.toContain("Grade")
  })

  it("truncates a long concept chip and keeps the full label in its title", async () => {
    const raw = "Contracts and Their Renewal Terms (ontology_src_profiles__hanbit.public.contracts)"
    const label = "Contracts and Their Renewal Terms"
    const long: ProfileTable = { ...SHEETS, name: "contracts", columns: [col("담당자id", { concepts: [{ id: "t-1", label: raw, kind: "term" }] })] }
    mockFetch({ "GET /sources": { sources: [SRC("a", "files", grade())] }, "GET /sources/a/profile": profile({ tables: [long] }) })
    const { panel } = await openPanel()
    const link = await within(panel).findByRole("link", { name: label })
    expect(link).toHaveAttribute("title", label)
    expect(link.querySelector(".truncate")).not.toBeNull()
  })

  it("shows min-max and top values once the grade is confirmed, rules stay masked", async () => {
    mockFetch({
      "GET /sources": { sources: [SRC("a", "files", grade({ effective: "S", confirmed: "S", confirmed_by: "o@x.org", confirmed_at: "2026-12-04T00:00:00Z" }))] },
      "GET /sources/a/profile": profile({ tables: [SHOWN] }),
    })
    const { panel } = await openPanel()
    await within(panel).findByText("0–39")
    expect(within(panel).getByText("alpha")).toBeInTheDocument()
    expect(within(panel).getAllByText("×20")).toHaveLength(2)
    expect(within(panel).getByText("Hidden · Personal-data rule")).toBeInTheDocument()
    expect(within(panel).queryByText(/Confirm the grade to see/)).toBeNull()
  })

  it("asks the profile again after confirming a grade in the panel", async () => {
    let confirmed = false
    const { calls } = mockFetch({
      "GET /sources": () => ({ sources: [SRC("a", "files", grade())] }),
      "PUT /sources/grades": () => { confirmed = true; return { sources: [] } },
      "GET /sources/a/profile": () => profile({ tables: confirmed ? [SHOWN] : [EMPLOYEES] }),
    })
    const { user, panel } = await openPanel()
    await within(panel).findByText(/Confirm the grade to see/)
    await user.click(within(panel).getByRole("button", { name: "Confirm" }))
    await within(panel).findByText("0–39")
    expect(calls.filter((c) => c.path === "/sources/a/profile").length).toBeGreaterThan(1)
  })

  it("renders a database source as lineage only", async () => {
    const db: SourceProfile = {
      source: "d", kind: "database", tables: [
        { name: "public.orders", rows: null, origin: { kind: "table" }, derived_from: [],
          columns: [{ name: "customer_id", type: "bigint", concepts: [],
                      references: { table: "public.customers", column: "id" } }] },
        { name: "public.big_orders", rows: null, origin: { kind: "view" }, derived_from: ["public.orders", "public.customers"],
          columns: [{ name: "id", type: "bigint", concepts: [] }] }],
    }
    mockFetch({ "GET /sources": { sources: [SRC("d", "database", grade())] }, "GET /sources/d/profile": db })
    const { panel } = await openPanel("d")
    await within(panel).findByText("public.orders")
    expect(within(panel).getByText("Database sources are never read for values.")).toBeInTheDocument()
    expect(within(panel).queryByRole("columnheader", { name: "Distinct" })).toBeNull()
    expect(within(panel).queryByRole("columnheader", { name: "Values" })).toBeNull()
    expect(within(panel).getAllByRole("columnheader", { name: "References" })).toHaveLength(2)
    expect(within(panel).getByText(/→ public\.customers\.id/)).toBeInTheDocument()
    expect(within(panel).getByText(/View · from public\.orders, public\.customers/)).toBeInTheDocument()
    expect(within(panel).getByText("Database table", { exact: false })).toBeInTheDocument()
  })

  it("explains an unavailable lineage and falls back to the flagged columns on error", async () => {
    mockFetch({
      "GET /sources": { sources: [SRC("d", "database", grade())] },
      "GET /sources/d/profile": { source: "d", kind: "database", tables: [], unavailable: "no_introspector" },
    })
    const { panel } = await openPanel("d")
    expect(await within(panel).findByText("Lineage is not available for this type of database.")).toBeInTheDocument()
  })

  it("shows the grade and reason of database columns and keeps flagged columns without a row", async () => {
    const db: SourceProfile = {
      source: "d", kind: "database",
      tables: [{ name: "public.customers", rows: null, origin: { kind: "table" }, derived_from: [],
                 columns: [{ name: "name", type: "text", concepts: [], grade: "C", rule: "name" }] }],
      flagged_elsewhere: [{ table: "legacy", column: "jumin", grade: "R", rule: "rrn" }],
    }
    mockFetch({ "GET /sources": { sources: [SRC("d", "database", grade())] }, "GET /sources/d/profile": db })
    const { panel } = await openPanel("d")
    const row = (await within(panel).findByText("name", { selector: "div" })).closest("tr") as HTMLElement
    expect(within(row).getByText("Person name")).toBeInTheDocument()
    expect(within(panel).getAllByRole("columnheader", { name: "Grade" })).toHaveLength(2)
    expect(within(panel).getByText("legacy")).toBeInTheDocument()
    expect(within(panel).getByText("jumin")).toBeInTheDocument()
  })

  it("explains why a table was skipped and when the profile is stale, in words", async () => {
    const skipped: ProfileTable = { name: "big", rows: null, origin: { kind: "file", file: "big.csv" }, derived_from: [], columns: [], skipped: "timeout" }
    mockFetch({
      "GET /sources": { sources: [SRC("a", "files", grade())] },
      "GET /sources/a/profile": profile({ tables: [skipped] }),
    })
    const { panel } = await openPanel()
    expect(await within(panel).findByText("This table was skipped at the last build (it took too long).")).toBeInTheDocument()
  })

  it("says the source changed when the profile is stale", async () => {
    mockFetch({
      "GET /sources": { sources: [SRC("a", "files", grade())] },
      "GET /sources/a/profile": { source: "a", kind: "files", tables: [], unavailable: "stale" },
    })
    const { panel } = await openPanel()
    expect(await within(panel).findByText(/The source changed after its columns were last read/)).toBeInTheDocument()
  })

  it("shows the panel in Korean", async () => {
    setLang("ko", false)
    mockFetch({ "GET /sources": { sources: [SRC("a", "files", grade())] }, "GET /sources/a/profile": profile() })
    const user = userEvent.setup()
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("button", { name: "a 상세" }))
    const panel = await screen.findByRole("dialog")
    expect(await within(panel).findByText(/어디서 왔나: employees\.sqlite/)).toBeInTheDocument()
    expect(within(panel).getAllByText("가려짐 · 등급 미확정")[0]).toBeInTheDocument()
    expect(within(panel).getByText("등급을 확정하면 값 요약이 보입니다(내부 이하일 때).")).toBeInTheDocument()
    await waitFor(() => expect(within(panel).getAllByRole("columnheader", { name: "쓰는 개념" })[0]).toBeInTheDocument())
  })
})
