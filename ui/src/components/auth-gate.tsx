/* The sign-in gate: `GET /api/auth/me` once at startup. Accounts off (or an older service
   without the route): the app as before. No answer (5xx, network): a retry notice, never the app. Accounts on and signed out: every page but the
   login and invitation pages goes to `/login?next=<the page>`. Any later 401
   `login_required` (the session ended) does the same; 403 `forbidden` shows a toast naming
   the missing permission (the UI hides what the role cannot do, the server decides). */

import { useQueryClient } from "@tanstack/react-query"
import { useEffect, type ReactNode } from "react"
import { Navigate, Outlet, useLocation } from "react-router"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import { ShellLoading } from "@/components/shell-loading"
import { Button } from "@/components/ui/button"
import { keys } from "@/hooks/queries"
import { dropUserData, signedOut, useMeQuery } from "@/hooks/use-auth"
import { t } from "@/i18n"
import { isLoginRequired, setAuthErrorHandler, type ApiError } from "@/lib/api"
import { AuthContext, isSigningOut, useMe, type Me } from "@/lib/auth"

export function AuthErrors() {
  const qc = useQueryClient()
  useEffect(() => {
    const onError = (err: ApiError) => {
      const permission = String(err.body?.permission ?? "")
      if (isLoginRequired(err)) {
        const me = qc.getQueryData<Me>(keys.me)
        if (me?.auth === "accounts") {
          if (me.authenticated) {
            dropUserData(qc)  // the next person to sign in here sees nothing of this session
            qc.setQueryData(keys.me, signedOut(me))
          }
        } else {
          void qc.invalidateQueries({ queryKey: keys.me })  // accounts were switched on meanwhile
        }
        return
      }
      toast.error(t("auth.forbidden", { permission }), { id: `forbidden:${permission}` })
    }
    setAuthErrorHandler(onError)
    return () => setAuthErrorHandler(null)
  }, [qc])
  return null
}

export function AuthGate({ children }: { children: ReactNode }) {
  const me = useMeQuery()
  if (me.isPending) {
    return <ShellLoading id="auth-loading" label={t("auth.loading")} />
  }
  // The answer decides whether a sign-in is needed, so without one nothing is shown: falling
  // back to "accounts off" here would open the app shell to a signed-out visitor whenever
  // the service answers 5xx or the network drops (a 404 is the one answer that means off).
  if (!me.data) {
    return (
      <main id="auth-unreachable" role="alert" className="grid min-h-svh place-items-center p-6">
        <div className="grid max-w-sm justify-items-start gap-3">
          <h1 className="text-heading-16 text-gray-1000">{t("auth.unreachable.title")}</h1>
          <p className="text-copy-14 text-gray-900">{t("auth.unreachable.body")}</p>
          <Button size="sm" disabled={me.isFetching} onClick={() => void me.refetch()}>
            {me.isFetching && <Loader2 className="animate-spin" aria-hidden />} {t("auth.unreachable.retry")}
          </Button>
        </div>
      </main>
    )
  }
  const value = me.data
  return (
    <AuthContext.Provider value={value}>
      <AuthErrors />
      {children}
    </AuthContext.Provider>
  )
}

/** Pages that need a signed-in user (every page but login and invitation). */
export function RequireAuth() {
  const me = useMe()
  const { pathname, search, hash } = useLocation()
  if (me.auth === "accounts" && !me.authenticated) {
    const here = pathname + search + hash
    // a deliberate sign-out leaves no way back to the page the previous user was on
    const to = here === "/" || isSigningOut() ? "/login" : `/login?next=${encodeURIComponent(here)}`
    return <Navigate to={to} replace />
  }
  return <Outlet />
}
