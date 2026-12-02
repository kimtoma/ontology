/// <reference types="node" />
import { readFileSync } from "node:fs"
import path from "node:path"
import { render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router"

import { LangToggle } from "@/components/lang-toggle"
import { ShellLoading } from "@/components/shell-loading"
import { LangProvider } from "@/i18n"

/* The CSS and HTML are read from disk: the vitest pipeline blanks CSS modules. */
const read = (rel: string) => readFileSync(path.resolve(import.meta.dirname, "../..", rel), "utf8")

describe("layout stability: font", () => {
  const css = read("src/index.css")

  it("declares a metric-matched Geist fallback right after Geist in the sans stack", () => {
    const face = /@font-face\s*{\s*font-family:\s*"Geist Fallback";[^}]*}/.exec(css)?.[0] ?? ""
    for (const prop of ["size-adjust", "ascent-override", "descent-override", "line-gap-override"]) {
      expect(face).toContain(prop)
    }
    expect(face).toMatch(/local\("Arial"\)/)
    expect(css).toMatch(/--font-sans:\s*"Geist Variable",\s*"Geist Fallback"/)
  })

  it("preloads the latin Geist subset with the HTML", () => {
    const html = read("index.html")
    expect(html).toMatch(/<link rel="preload" as="font" type="font\/woff2" crossorigin\s+href="[^"]*geist-latin-wght-normal\.woff2"/)
  })
})

describe("layout stability: shell", () => {
  it("the loading frame fills the viewport like the shell (no inset margin)", () => {
    render(<ShellLoading id="project-loading" label="Checking" />)
    const frame = document.getElementById("project-loading")!
    expect(frame).toHaveAttribute("role", "status")
    expect(frame.className).toContain("h-svh")
    expect(frame.className).not.toMatch(/(^|\s)m-\d/)
    // the 3.5 rem header row the shell draws is already there
    expect(frame.querySelector(".h-14")).not.toBeNull()
  })

  it("the status badge is sized for its widest state, not the one it shows", () => {
    // read from the source: the badge needs the whole shell and its queries to render
    const src = read("src/components/app-shell.tsx")
    const badge = /id="status-badge"[\s\S]*?className="([^"]*)"/.exec(src)?.[1] ?? ""
    expect(badge).toContain("whitespace-nowrap")
    // a hidden ::before sizer carries the widest label (+ provider on sm+) in one grid cell
    expect(src).toContain('before:content-[attr(data-sizer)] sm:before:content-[attr(data-sizer-wide)]')
    expect(src).toMatch(/\["checking", "ok", "warn", "error"\]/)
  })

  it("the language button has one width for both languages", () => {
    for (const lang of ["ko", "en"]) {
      localStorage.setItem("ontology.lang", lang)
      const { unmount } = render(
        <LangProvider><MemoryRouter><LangToggle /></MemoryRouter></LangProvider>,
      )
      const button = screen.getByRole("button")
      expect(button.className).toContain("w-15")
      expect(button.className).toContain("justify-center")
      unmount()
    }
  })

  it("the sidebar footer line cannot wrap into a second row", () => {
    expect(read("src/components/app-shell.tsx")).toMatch(/<p className="truncate px-2 text-xs/)
  })
})
