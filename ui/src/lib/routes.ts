/** Where an old route lands: /runs -> /sources, /concepts -> /ontology
    (playground chips of older services link `/concepts?concept=<store id>`, the concept API
    id is `concept-<store id>`), and the pages that were removed go to the page that took over
    their job. null = not an old route. */
export function legacyTarget(pathname: string, search: string): string | null {
  const params = new URLSearchParams(search)
  if (pathname === "/runs" || pathname === "/build") return "/sources"
  if (pathname === "/exports") {  // exports are a view of the Ontology page
    params.set("view", "exports")
    return `/ontology?${params.toString()}`
  }
  if (pathname === "/verify") return "/playground"
  if (pathname === "/concepts") {
    const concept = params.get("concept")
    if (concept && !/^(term|concept)-/.test(concept)) params.set("concept", `concept-${concept}`)
    const qs = params.toString()
    return `/ontology${qs ? `?${qs}` : ""}`
  }
  return null
}
