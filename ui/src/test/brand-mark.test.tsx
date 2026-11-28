import { render } from "@testing-library/react"

import { BrandMark } from "@/components/brand-mark"

/* The 6D "Daylight Orbit" mark: an open ring and a satellite in its gap. Colours come from
   CSS variables (--brand-ring/--brand-sat), so it reads in the light and dark themes. */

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

it("draws the ring and the satellite with theme colour variables", () => {
  const { container } = render(<BrandMark className="extra" />)
  const svg = container.querySelector("svg")!
  expect(svg.classList.contains("brand-mark")).toBe(true)
  expect(svg.classList.contains("extra")).toBe(true)
  expect(svg.querySelector("path.brand-ring")?.getAttribute("stroke")).toBe("var(--brand-ring)")
  expect(svg.querySelector("circle.brand-sat")?.getAttribute("fill")).toBe("var(--brand-sat)")
})
