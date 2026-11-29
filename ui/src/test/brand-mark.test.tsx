import { render } from "@testing-library/react"

import { BrandMark } from "@/components/brand-mark"

/* The 7-O1 "Two-half O" mark: a foreground left half, an accent right half and a foreground
   stem. Colours come from CSS variables (--brand-fg/--brand-accent), so it reads in the light
   and dark themes. */

it("is decorative by default: hidden from assistive technology", () => {
  const { container } = render(<BrandMark />)
  const svg = container.querySelector("svg")!
  expect(svg.getAttribute("aria-hidden")).toBe("true")
  expect(svg.getAttribute("role")).toBeNull()
  expect(svg.querySelector("title")).toBeNull()
  expect(svg.getAttribute("width")).toBe("24")
  expect(svg.getAttribute("height")).toBe("24")
})

it("becomes a labelled image when given a title", () => {
  const { getByRole } = render(<BrandMark title="Ontology" size={40} />)
  const svg = getByRole("img", { name: "Ontology" })
  expect(svg.getAttribute("aria-hidden")).toBeNull()
  expect(svg.querySelector("title")?.textContent).toBe("Ontology")
  expect(svg.getAttribute("width")).toBe("40")
})

it("draws the two halves and the stem on the 24-unit grid with theme colour variables", () => {
  const { container } = render(<BrandMark className="extra" />)
  const svg = container.querySelector("svg")!
  expect(svg.classList.contains("brand-mark")).toBe(true)
  expect(svg.classList.contains("extra")).toBe(true)
  expect(svg.getAttribute("viewBox")).toBe("0 0.25 24 24")
  const group = svg.querySelector("g")!
  expect(group.getAttribute("stroke-width")).toBe("2.2")
  expect(group.getAttribute("stroke-linecap")).toBe("round")
  const left = svg.querySelector("path.brand-left")!
  const accent = svg.querySelector("path.brand-accent")!
  const stem = svg.querySelector("path.brand-stem")!
  expect(left.getAttribute("d")).toBe("M12 3A7 7 0 0 0 12 17")
  expect(left.getAttribute("stroke")).toBe("var(--brand-fg)")
  expect(accent.getAttribute("d")).toBe("M12 3A7 7 0 0 1 12 17")
  expect(accent.getAttribute("stroke")).toBe("var(--brand-accent)")
  expect(stem.getAttribute("d")).toBe("M12 17v4.5")
  expect(stem.getAttribute("stroke")).toBe("var(--brand-fg)")
  // The accent half is drawn above the left half, the stem last (its cap closes the O).
  expect([...svg.querySelectorAll("path")].map((p) => p.getAttribute("class")))
    .toEqual(["brand-left", "brand-accent", "brand-stem"])
})
