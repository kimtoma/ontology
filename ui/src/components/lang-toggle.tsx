import { Globe } from "lucide-react"
import { useEffect, useRef } from "react"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { LANG_NAMES, LANGS, useLang, useT, type Lang } from "@/i18n"
import { cn } from "@/lib/utils"

/** Set (to the time of the switch) before the switch re-mounts the tree, so the new trigger
    takes the focus back. A trigger that mounts much later (the mobile sidebar sheet closes on
    the re-mount and opens again some time after) does not take it. */
let refocusAt = 0
const REFOCUS_MS = 2000

export interface ToggleProps {
  /** Where the menu opens (default: below, aligned to the end). */
  menuSide?: "top" | "right" | "bottom" | "left"
  menuAlign?: "start" | "center" | "end"
  /** A tooltip beside the button (the collapsed icon sidebar); none when unset. */
  tooltip?: string
  className?: string
}

/** The language switch (sidebar footer and sign-in page): a globe button with English and
    Korean (each in its own language). The language code hides in the collapsed icon sidebar. */
export function LangToggle({ menuSide, menuAlign = "end", tooltip, className }: ToggleProps) {
  const t = useT()
  const [lang, setLang] = useLang()
  const trigger = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (refocusAt && Date.now() - refocusAt < REFOCUS_MS) trigger.current?.focus()
    refocusAt = 0
  }, [])
  const button = (
    <DropdownMenuTrigger asChild>
      <Button ref={trigger} variant="ghost" size="sm" id="lang-toggle" data-lang={lang}
              aria-label={t("shell.lang.label", { lang: LANG_NAMES[lang] })}
              className={cn("gap-1.5 px-2 group-data-[collapsible=icon]:size-8 group-data-[collapsible=icon]:px-0",
                            className)}>
        <Globe className="size-4" aria-hidden />
        <span className="text-xs font-medium uppercase group-data-[collapsible=icon]:hidden">{lang}</span>
      </Button>
    </DropdownMenuTrigger>
  )
  return (
    <DropdownMenu>
      {tooltip ? (
        <Tooltip>
          <TooltipTrigger asChild>{button}</TooltipTrigger>
          <TooltipContent side="right" align="center">{tooltip}</TooltipContent>
        </Tooltip>
      ) : button}
      <DropdownMenuContent side={menuSide} align={menuAlign} id="lang-menu">
        <DropdownMenuRadioGroup value={lang}
                                onValueChange={(v) => { if (v !== lang) refocusAt = Date.now(); setLang(v as Lang) }}>
          {LANGS.map((l) => (
            <DropdownMenuRadioItem key={l} value={l} lang={l} data-lang-option={l}>
              {LANG_NAMES[l]}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
