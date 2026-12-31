/* The Authority surface (bring your own agent): what a person decides, in one calm column.
   Three views switched by `?tab=` (the shell's Authority tabs): the decision feed, the
   personal agents, and the claim proof card (`?q=` is checked right away). */

import { useState } from "react"
import { useSearchParams } from "react-router"

import { AuthorityAgents } from "@/components/authority-agents"
import { AuthorityFeed } from "@/components/authority-feed"
import type { AuthorityTabId } from "@/components/nav"
import { VerifyCard } from "@/components/verify-card"
import { useT, type MessageKey } from "@/i18n"

const TABS: AuthorityTabId[] = ["feed", "agents", "verify"]

/** The view a `?tab=` value names; anything else is the feed (as in the shell). */
const authorityTab = (raw: string | null): AuthorityTabId =>
  (TABS as string[]).includes(raw ?? "") ? raw as AuthorityTabId : "feed"

export default function AuthorityPage() {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const tab = authorityTab(params.get("tab"))
  const q = params.get("q") ?? ""
  // the card starts from the `?q=` it arrived with; a statement typed into it is written back
  // to the URL (linkable, reloadable)
  // without starting the card again. `seed` always follows the URL, so leaving the view and
  // coming back shows what the URL says now (a cleared statement stays cleared); `run` changes
  // only when the URL was changed from outside the card, which is what starts it again.
  const [own, setOwn] = useState<string | null>(null)
  const [seed, setSeed] = useState(q)
  const [run, setRun] = useState(0)
  if (q !== seed) {
    setSeed(q)
    if (q !== own) { setRun(run + 1); setOwn(null) }
  }
  const keepStatement = (statement: string) => {
    setOwn(statement.trim())
    const next = new URLSearchParams(params)
    if (statement.trim()) next.set("q", statement.trim())
    else next.delete("q")
    if (next.toString() !== params.toString()) setParams(next, { replace: true })
  }
  return (
    <div id="authority" data-tab={tab} className="mx-auto max-w-[960px] space-y-8">
      <header className="space-y-2">
        <h1 className="text-heading-24">{t(`authority.${tab}.title` as MessageKey)}</h1>
        <p className="max-w-prose text-copy-14 text-gray-900">{t(`authority.${tab}.description` as MessageKey)}</p>
      </header>
      {tab === "feed" ? <AuthorityFeed />
        : tab === "agents" ? <AuthorityAgents />
        : <VerifyCard key={run} initialStatement={seed} autoRun={!!seed} onStatementChange={keepStatement} />}
    </div>
  )
}
