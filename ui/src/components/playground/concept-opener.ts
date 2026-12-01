import { createContext } from "react"

/** Opens a concept in the side panel of the page (Playground), beside the answer; *node*: its
    node in the graph when that is another id (a concept folded into a Term). null = chips
    link to the Ontology page. */
export const ConceptOpener = createContext<((id: string, node?: string | null) => void) | null>(null)
