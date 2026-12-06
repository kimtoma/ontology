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

createRoot(document.getElementById("root")!).render(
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
)
