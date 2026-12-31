/* The account menu at the foot of the sidebar (accounts mode only): a profile row with the
   initials, name and email that opens the role in the current project, an admin badge,
   "Change password", "Users" (admins), the language and theme choices and
   "Sign out". */

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { ChevronsUpDown, Globe, KeyRound, Loader2, LogOut, Monitor, Moon, ShieldCheck, Sun, Users } from "lucide-react"
import { useTheme } from "next-themes"
import { useRef, useState, type FormEvent } from "react"
import { useNavigate } from "react-router"
import { toast } from "sonner"

import { keys } from "@/hooks/queries"
import { useSignedOut } from "@/hooks/use-auth"
import { NewPasswordFields, PasswordInput } from "@/components/password-field"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuRadioGroup,
  DropdownMenuRadioItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem, useSidebar } from "@/components/ui/sidebar"
import { LANG_NAMES, LANGS, useLang, useT, type Lang } from "@/i18n"
import { noteLangSwitch, useRefocusAfterLangSwitch } from "@/lib/lang-refocus"
import { authApi, authErrorMessage, newPasswordOk, noteSigningOut, roleLabel, useMe, useRole } from "@/lib/auth"
import { FormError } from "@/pages/login"
import { toastError } from "@/lib/toast-error"

function initials(name: string, email: string): string {
  const base = name.trim() || email
  return base.charAt(0).toUpperCase() || "?"
}

export function ChangePasswordDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const t = useT()
  const me = useMe()
  const needsCurrent = me.user?.has_password ?? true
  const [current, setCurrent] = useState("")
  const [next, setNext] = useState("")
  const [confirm, setConfirm] = useState("")
  const [tried, setTried] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const reset = () => { setCurrent(""); setNext(""); setConfirm(""); setTried(false); setProblem(null) }
  const qc = useQueryClient()
  const change = useMutation({
    mutationFn: () => authApi.changePassword(needsCurrent ? current : null, next),
    onSuccess: () => {
      // a first password now exists: the next change asks for it (`has_password`)
      void qc.invalidateQueries({ queryKey: keys.me })
      toast.success(t("auth.changePassword.done"))
      reset()
      onOpenChange(false)
    },
    onError: (err) => setProblem(authErrorMessage(err)),
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    setTried(true)
    if ((needsCurrent && !current) || !newPasswordOk(next, confirm)) return
    setProblem(null)
    change.mutate()
  }
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!change.isPending) { if (!o) reset(); onOpenChange(o) } }}>
      <DialogContent className="sm:max-w-md" id="password-dialog">
        <DialogHeader>
          <DialogTitle>{t("auth.changePassword.title")}</DialogTitle>
          <DialogDescription>{t("auth.changePassword.description")}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="grid gap-4" noValidate id="password-form" method="post">
          <input type="text" name="username" autoComplete="username" hidden readOnly value={me.user?.email ?? ""} />
          {needsCurrent && (
            <PasswordInput id="password-current" label={t("auth.changePassword.current")} value={current}
                           onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" required
                           maxLength={1024} autoFocus aria-invalid={tried && !current ? true : undefined} />
          )}
          <NewPasswordFields idPrefix="password-new" value={next} confirm={confirm} onValue={setNext}
                             onConfirm={setConfirm} showErrors={tried}
                             labels={{ password: "auth.changePassword.new", confirm: "auth.changePassword.confirm" }} />
          <FormError id="password-error" message={problem} />
          <DialogFooter>
            <Button type="button" variant="outline" disabled={change.isPending} onClick={() => { reset(); onOpenChange(false) }}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" disabled={change.isPending} id="btn-password-save">
              {change.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("auth.changePassword.submit")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export function UserMenu() {
  const t = useT()
  const me = useMe()
  const role = useRole()
  const navigate = useNavigate()
  const signedOut = useSignedOut()
  const [changing, setChanging] = useState(false)
  const { isMobile, state } = useSidebar()
  const collapsed = state === "collapsed" && !isMobile
  const [lang, setLang] = useLang()
  const { theme, setTheme } = useTheme()
  const trigger = useRef<HTMLButtonElement>(null)
  // a language switch re-mounts the tree: the account row takes the focus back
  useRefocusAfterLangSwitch(trigger)
  const themeNow = theme === "light" || theme === "dark" ? theme : "system"
  const logout = useMutation({
    mutationFn: authApi.logout,
    onSuccess: () => {
      noteSigningOut(true)
      navigate("/login", { replace: true })
      signedOut()
      toast.success(t("auth.logout.done"))
    },
    onError: (err) => toastError(err, t("auth.logout.failed"), { description: authErrorMessage(err) }),
  })
  if (me.auth !== "accounts" || !me.user) return null
  const { user } = me
  const display = user.name.trim() || user.email
  return (
    <>
      <SidebarMenu>
        <SidebarMenuItem>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <SidebarMenuButton ref={trigger} size="lg" id="user-menu" tooltip={display}
                                 aria-label={t("auth.menu.label", { name: display })}
                                 className="data-[state=open]:bg-sidebar-accent">
                <span aria-hidden className="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary/10
                                             text-xs font-semibold text-primary">
                  {initials(user.name, user.email)}
                </span>
                <span className="grid min-w-0 flex-1 text-left leading-tight">
                  <span className="flex min-w-0 items-center gap-1">
                    <span className="truncate font-medium">{display}</span>
                    {me.is_admin && <ShieldCheck className="size-3.5 shrink-0 text-primary" aria-hidden />}
                  </span>
                  {user.name.trim() && <span className="truncate text-xs text-muted-foreground">{user.email}</span>}
                </span>
                <ChevronsUpDown className="ml-auto size-4" aria-hidden />
              </SidebarMenuButton>
            </DropdownMenuTrigger>
            {/* above the row in the open sidebar (and the mobile sheet); beside it, bottom-aligned,
                in the collapsed icon sidebar */}
            <DropdownMenuContent side={collapsed ? "right" : "top"} align={collapsed ? "end" : "start"} sideOffset={4}
                                 className="w-(--radix-dropdown-menu-trigger-width) min-w-64" id="user-menu-content">
              <DropdownMenuLabel className="grid gap-1 font-normal">
                <span className="flex min-w-0 items-center gap-2">
                  <span className="truncate font-medium" id="user-menu-name">{display}</span>
                  {me.is_admin && <Badge variant="secondary" id="user-menu-admin" className="shrink-0"><ShieldCheck aria-hidden /> {t("auth.menu.admin")}</Badge>}
                </span>
                {user.name.trim() && <span className="truncate text-xs text-muted-foreground" id="user-menu-email">{user.email}</span>}
                {role && role !== "admin" && (
                  <span className="text-xs text-muted-foreground" id="user-menu-role" data-role={role}>
                    {t("auth.menu.role", { role: roleLabel(role) })}
                  </span>
                )}
              </DropdownMenuLabel>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => setChanging(true)} id="user-menu-password">
                <KeyRound aria-hidden /> {t("auth.menu.password")}
              </DropdownMenuItem>
              {me.is_admin && (
                <DropdownMenuItem onSelect={() => navigate("/users")} id="user-menu-users">
                  <Users aria-hidden /> {t("auth.menu.users")}
                </DropdownMenuItem>
              )}
              <DropdownMenuSeparator />
              {/* the language and theme choices, inline: one tap each, also on a phone */}
              <DropdownMenuLabel id="user-menu-lang" data-lang={lang}
                                 className="flex items-center gap-2 text-xs font-normal text-muted-foreground">
                <Globe className="size-3.5" aria-hidden /> {t("shell.lang")}
              </DropdownMenuLabel>
              <DropdownMenuRadioGroup value={lang} aria-labelledby="user-menu-lang" id="lang-menu"
                                      onValueChange={(v) => { if (v !== lang) noteLangSwitch(); setLang(v as Lang) }}>
                {LANGS.map((l) => (
                  <DropdownMenuRadioItem key={l} value={l} lang={l} data-lang-option={l}>
                    {LANG_NAMES[l]}
                  </DropdownMenuRadioItem>
                ))}
              </DropdownMenuRadioGroup>
              <DropdownMenuSeparator />
              <DropdownMenuLabel id="user-menu-theme" data-theme={themeNow}
                                 className="flex items-center gap-2 text-xs font-normal text-muted-foreground">
                {themeNow === "light" ? <Sun className="size-3.5" aria-hidden />
                  : themeNow === "dark" ? <Moon className="size-3.5" aria-hidden />
                  : <Monitor className="size-3.5" aria-hidden />}
                {t("shell.theme.title")}
              </DropdownMenuLabel>
              <DropdownMenuRadioGroup value={themeNow} onValueChange={setTheme} aria-labelledby="user-menu-theme"
                                      id="theme-menu">
                <DropdownMenuRadioItem value="light">{t("shell.theme.light")}</DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="dark">{t("shell.theme.dark")}</DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="system">{t("shell.theme.system")}</DropdownMenuRadioItem>
              </DropdownMenuRadioGroup>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => logout.mutate()} disabled={logout.isPending} id="user-menu-logout">
                <LogOut aria-hidden /> {t("auth.menu.logout")}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </SidebarMenuItem>
      </SidebarMenu>
      <ChangePasswordDialog open={changing} onOpenChange={setChanging} />
    </>
  )
}
