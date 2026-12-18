import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { ThemeProvider } from "next-themes"
import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { BrowserRouter } from "react-router"

import App from "@/App"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import { keys, retryUnlessCleared } from "@/hooks/queries"
import { LangProvider } from "@/i18n"
import { resolveLang } from "@/i18n/core"
import { isClearanceRefusal, isProjectStale } from "@/lib/api"
/* Self-hosted fonts (SIL OFL 1.1): Geist Sans/Mono, and Pretendard as the Korean fallback in
   unicode-range chunks, so only the chunks a page needs are downloaded. */
import "@fontsource-variable/geist/wght.css"
import "@fontsource-variable/geist-mono/wght.css"
import "pretendard/dist/web/variable/pretendardvariable-dynamic-subset.css"
import "@/index.css"

/* A request that finds its project gone (renamed elsewhere: 404 unknown_project) or archived
   (409 project_archived) refreshes the project list: the route then redirects to the default
   project, or the archived banner appears. A 403 `clearance` (a grade or clearance changed
   meanwhile) refreshes it too: the project then reads as locked and its pages show the blocked
   state; it raises no toast and is not retried. */
const onApiError = (err: unknown) => {
  if (isProjectStale(err) || isClearanceRefusal(err)) void queryClient.invalidateQueries({ queryKey: keys.projects })
}

const queryClient: QueryClient = new QueryClient({
  queryCache: new QueryCache({ onError: onApiError }),
  mutationCache: new MutationCache({ onError: onApiError }),
  defaultOptions: {
    queries: { retry: retryUnlessCleared, refetchOnWindowFocus: false, staleTime: 5_000 },
  },
})

/* First paint waits (at most 1.5 s) for the faces the page is set in. With font-display: swap the
   swap happened ~0.5 s in and re-wrapped long paragraphs (the metric-matched fallback is only an
   average), moving every block under a page header by a line. The Geist subset is preloaded in
   index.html, so this is normally a few milliseconds; Korean pages also wait for the Pretendard
   chunks covering common syllables. */
const HANGUL = "\uC774\uB2E4\uC758\uC5D0\uB294\uAC00\uC744\uB97C\uB85C\uACE0\uD558\uC11C\uC9C0\uD55C\uAE30\uC2A4\uB3C4\uC0AC\uB9AC\uC778\uB300\uC788\uC790\uC73C\uC5B4\uC544\uC2DC\uC218\uC815\uBCF4\uC81C\uAC83\uADF8\uB2C8\uC18C\uC6D0\uBD80\uC18C\uD2B8\uC628\uD1A8\uB85C\uC9C0\uAC80\uD1A0"
const fontsReady = typeof document !== "undefined" && document.fonts
  ? Promise.race([
    Promise.all([
      document.fonts.load('1em "Geist Variable"', "Aa"),
      document.fonts.load('600 1em "Geist Variable"', "Aa"),
      ...(resolveLang() === "ko" ? [document.fonts.load('1em "Pretendard Variable"', HANGUL)] : []),
    ]).catch(() => undefined),
    new Promise((r) => setTimeout(r, 1500)),
  ])
  : Promise.resolve()

void fontsReady.then(() => createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      <QueryClientProvider client={queryClient}>
        <LangProvider>
          <BrowserRouter basename="/ui">
            <TooltipProvider delayDuration={300}>
              <App />
              <Toaster richColors closeButton position="top-right" />
            </TooltipProvider>
          </BrowserRouter>
        </LangProvider>
      </QueryClientProvider>
    </ThemeProvider>
  </StrictMode>,
))
