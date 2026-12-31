import { useQuery } from "@tanstack/react-query"
import { BookOpen, FolderKanban, FolderOpen, Search } from "lucide-react"
import { useEffect, useState } from "react"
import { useLocation, useNavigate } from "react-router"

import { hubPath, OPEN_CMDK_EVENT, SETUP, useCommandPages } from "@/components/nav"
import {
  CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList,
} from "@/components/ui/command"
import { keys, useProjects } from "@/hooks/queries"
import { useT } from "@/i18n"
import { api, parseConceptName } from "@/lib/api"
import { CKIND_LABEL, ORIGIN_LABEL } from "@/lib/labels"
import { pagePathname, projectName, projectPath, useLocked, useProject, useProjectPath } from "@/lib/project"

/** ⌘K / Ctrl+K: jump to any page, switch projects or live-search ontology concepts. */
export function CommandMenu() {
  const t = useT()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState("")
  const [debounced, setDebounced] = useState("")
  const navigate = useNavigate()
  const path = useProjectPath()
  const scope = useProject()
  const locked = useLocked()
  const projects = useProjects()
  const page = pagePathname(useLocation().pathname)
  const pages = useCommandPages()

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault()
        setOpen((o) => !o)
      }
    }
    const onOpenEvent = () => setOpen(true)
    document.addEventListener("keydown", onKey)
    window.addEventListener(OPEN_CMDK_EVENT, onOpenEvent)
    return () => {
      document.removeEventListener("keydown", onKey)
      window.removeEventListener(OPEN_CMDK_EVENT, onOpenEvent)
    }
  }, [])

  useEffect(() => {
    const trimmed = text.trim()
    if (!open || trimmed.length < 2) return
    const timer = window.setTimeout(() => setDebounced(trimmed), 180)
    return () => window.clearTimeout(timer)
  }, [open, text])

  const trimmed = text.trim()
  const queryText = open && trimmed.length >= 2 && debounced === trimmed ? debounced : ""
  const conceptSearch = useQuery({
    queryKey: keys.concepts({ q: queryText, size: 6, cmdk: true }),
    queryFn: () => api.concepts({ q: queryText, size: 6 }),
    enabled: open && queryText.length >= 2 && !locked,
    retry: false,
    staleTime: 30_000,
  })
  const matchedConcepts = conceptSearch.data?.items ?? []

  const goTo = (to: string) => { setOpen(false); setText(""); setDebounced(""); navigate(to) }
  const go = (to: string) => goTo(path(to))
  const others = (projects.data?.projects ?? []).filter((p) => p.slug !== scope?.slug)

  return (
    <CommandDialog
      open={open}
      onOpenChange={(next) => { setOpen(next); if (!next) { setText(""); setDebounced("") } }}
      title={t("cmd.title")}
      description={t("cmd.description")}
    >
      <CommandInput placeholder={t("cmd.placeholder")} value={text} onValueChange={setText} />
      <CommandList>
        <CommandEmpty>
          {conceptSearch.isFetching && queryText.length >= 2 ? t("cmd.searching") : t("cmd.empty")}
        </CommandEmpty>

        {text.trim() && (
          <CommandGroup heading={matchedConcepts.length ? t("cmd.conceptsMatched") : t("cmd.concepts")}>
            {matchedConcepts.map((c) => {
              const { title, tableTag } = parseConceptName(c.name)
              return (
                <CommandItem
                  key={c.id}
                  data-cmd-concept={c.id}
                  value={`concept ${c.id} ${c.name} ${c.synonyms.join(" ")} ${queryText}`}
                  onSelect={() => go(`/ontology?concept=${encodeURIComponent(c.id)}`)}
                >
                  <BookOpen className="size-4 text-gray-900" aria-hidden />
                  <span className="truncate font-medium text-gray-1000">{title}</span>
                  {tableTag && (
                    <code className="hidden truncate font-mono text-label-12 text-gray-900 sm:inline">
                      {tableTag}
                    </code>
                  )}
                  <span className="ml-auto shrink-0 text-label-12 text-gray-900">
                    {CKIND_LABEL[c.kind] ?? c.kind} · {ORIGIN_LABEL[c.origin] ?? c.origin}
                  </span>
                </CommandItem>
              )
            })}
            {/* the catalogue search is always offered below, so the list is never "empty":
                while the matches are on their way, say so here */}
            {conceptSearch.isFetching && queryText.length >= 2 && !matchedConcepts.length && (
              <p role="status" className="px-2 py-1.5 text-label-13 text-gray-900" id="cmd-searching">{t("cmd.searching")}</p>
            )}
            <CommandItem
              value={`concept-search ${text}`}
              onSelect={() => go(`/ontology?q=${encodeURIComponent(text.trim())}`)}
            >
              <Search className="size-4 text-gray-900" aria-hidden />
              <span>{t("cmd.search", { text: text.trim() })}</span>
            </CommandItem>
          </CommandGroup>
        )}

        <CommandGroup heading={t("cmd.pages")}>
          {pages.map((n) => {
            const isSetup = n.id === SETUP.id
            const label = isSetup ? t("cmd.setup") : n.label
            return (
              <CommandItem
                key={n.path}
                data-cmd={n.id}
                value={`${label} ${n.label} ${n.hint} ${n.path}`}
                onSelect={() => go(hubPath(n.path))}
              >
                <n.icon className="size-4 text-gray-900" aria-hidden />
                <span>{label}</span>
                <span className="ml-auto truncate text-label-12 text-gray-900">
                  {isSetup ? "/setup" : n.hint}
                </span>
              </CommandItem>
            )
          })}
        </CommandGroup>

        <CommandGroup heading={t("cmd.projects")}>
          {others.map((p) => (
            <CommandItem
              key={p.slug}
              value={`project ${p.slug} ${projectName(p)}`}
              data-cmd-project={p.slug}
              onSelect={() => goTo(projectPath(p.slug, page.startsWith("/projects") || page.startsWith("/users") ? "/" : page))}
            >
              <FolderOpen className="size-4 text-gray-900" aria-hidden />
              <span>{t("cmd.switchProject", { name: projectName(p) })}</span>
              {p.archived && <span className="ml-auto text-label-12 text-gray-900">{t("projects.archived")}</span>}
            </CommandItem>
          ))}
          <CommandItem value={`${t("projects.all")} /projects`} onSelect={() => goTo("/projects")} data-cmd="projects">
            <FolderKanban className="size-4 text-gray-900" aria-hidden />
            <span>{t("projects.all")}</span>
          </CommandItem>
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  )
}
