import { Globe } from "lucide-react"
import { useRef } from "react"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { LANG_NAMES, LANGS, useLang, useT, type Lang } from "@/i18n"
import { noteLangSwitch, useRefocusAfterLangSwitch } from "@/lib/lang-refocus"
import { cn } from "@/lib/utils"

export interface ToggleProps {
  /** Where the menu opens (default: below, aligned to the end). */
  menuSide?: "top" | "right" | "bottom" | "left"
  menuAlign?: "start" | "center" | "end"
  /** A tooltip beside the button (the collapsed icon sidebar); none when unset. */
  tooltip?: string
  className?: string
}

/** The language switch (sign-in page, and the sidebar footer when accounts are off; with
    accounts it is in the account menu): a globe button with English and
    Korean (each in its own language). The language code hides in the collapsed icon sidebar. */
export function LangToggle({ menuSide, menuAlign = "end", tooltip, className }: ToggleProps) {
  const t = useT()
  const [lang, setLang] = useLang()
  const trigger = useRef<HTMLButtonElement>(null)
  useRefocusAfterLangSwitch(trigger)
  const button = (
    <DropdownMenuTrigger asChild>
      <Button ref={trigger} variant="ghost" size="sm" id="lang-toggle" data-lang={lang}
              aria-label={t("shell.lang.label", { lang: LANG_NAMES[lang] })}
              className={cn("w-15 justify-center gap-1.5 px-2 group-data-[collapsible=icon]:size-8 group-data-[collapsible=icon]:px-0",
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
                                onValueChange={(v) => { if (v !== lang) noteLangSwitch(); setLang(v as Lang) }}>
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
