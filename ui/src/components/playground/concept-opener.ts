import { createContext } from "react"

/** Opens a concept in the side panel of the page (Playground), beside the answer. null = chips
    link to the Ontology page. */
export const ConceptOpener = createContext<((id: string) => void) | null>(null)
