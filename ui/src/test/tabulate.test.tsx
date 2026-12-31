import { render, screen } from "@testing-library/react"

import { ResultTable } from "@/components/playground/result-table"
import { tabulate } from "@/lib/tabulate"

describe("tabulate", () => {
  it("reads records, positional rows and the engine's list of JSON strings", () => {
    expect(tabulate('[{"n": 40}]')).toEqual({ columns: ["n"], rows: [[40]] })
    expect(tabulate(['[{"a": 1}]', '[{"a": 2, "b": 3}]'])).toEqual({ columns: ["a", "b"], rows: [[1, undefined], [2, 3]] })
    expect(tabulate([[1, 2], [3]], ["x", "y"])).toEqual({ columns: ["x", "y"], rows: [[1, 2], [3]] })
    expect(tabulate("not json")).toBeNull()
  })

  it("takes a very large positional result without overflowing the stack", () => {
    const rows = Array.from({ length: 200_000 }, (_, i) => [i, i + 1])
    const out = tabulate(rows)!
    expect(out.columns).toEqual(["col1", "col2"])
    expect(out.rows).toHaveLength(200_000)
  })

  it("does not read a positional row as a record when rows and records are mixed", () => {
    const out = tabulate([{ a: 1 }, [2, 3]])!
    expect(out.columns).toEqual(["value"])
    expect(out.rows).toHaveLength(2)
  })
})

describe("ResultTable", () => {
  it("shows two columns of the same name without a duplicate-key warning", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {})
    render(<ResultTable columns={["name", "name"]} rows={[["a", "b"]]} id="t" />)
    expect(screen.getAllByRole("columnheader")).toHaveLength(2)
    expect(screen.getByText("a")).toBeInTheDocument()
    expect(screen.getByText("b")).toBeInTheDocument()
    expect(error.mock.calls.flat().join(" ")).not.toMatch(/same key/)
    error.mockRestore()
  })
})
