/* The first paint before the project list (and sign-in state) is known: the same frame as the
   real shell, so the app shell replacing it moves nothing. A full-viewport box (no margin: the
   old inset skeleton sat 24 px in and jumped to 0,0), with the sidebar column (16 rem, or the
   3 rem icon rail when the user collapsed it) and the 3.5 rem header the shell draws. */

import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"

function sidebarOpen(): boolean {
  if (typeof window === "undefined") return true
  const saved = typeof document === "undefined" ? undefined
    : document.cookie.match(/(?:^|;\s*)sidebar_state=(true|false)/)?.[1]
  return window.innerWidth >= 1024 && saved !== "false"
}

export function ShellLoading({ id, label }: { id: string; label?: string }) {
  const open = sidebarOpen()
  return (
    <div id={id} role="status" aria-label={label} className="flex h-svh w-full">
      {/* the sidebar is an off-canvas sheet below md, so there is no column there */}
      <div aria-hidden className={cn("hidden shrink-0 border-r border-gray-400 md:block",
                                     open ? "w-64" : "w-12")} />
      <div className="flex min-w-0 flex-1 flex-col">
        <div aria-hidden className="h-14 shrink-0 border-b border-gray-400" />
        <Skeleton aria-hidden className="m-6 flex-1" />
      </div>
    </div>
  )
}
