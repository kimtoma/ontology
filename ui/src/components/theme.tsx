import { Monitor, Moon, Sun } from "lucide-react"
import { useTheme } from "next-themes"

import type { ToggleProps } from "@/components/lang-toggle"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { useT } from "@/i18n"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

/** The theme switch (sign-in page, and the sidebar footer when accounts are off; with accounts
    it is in the account menu): light, dark or the system's. */
export function ThemeToggle({ menuSide, menuAlign = "end", tooltip, className }: ToggleProps) {
  const { theme, setTheme } = useTheme()
  const t = useT()
  const button = (
    <DropdownMenuTrigger asChild>
      <Button variant="ghost" size="icon" aria-label={t("shell.theme")} className={className}>
        <Sun className="size-4 dark:hidden" aria-hidden />
        <Moon className="hidden size-4 dark:block" aria-hidden />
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
      <DropdownMenuContent side={menuSide} align={menuAlign}>
        <DropdownMenuRadioGroup value={theme ?? "system"} onValueChange={setTheme}>
          <DropdownMenuRadioItem value="light"><Sun aria-hidden /> {t("shell.theme.light")}</DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="dark"><Moon aria-hidden /> {t("shell.theme.dark")}</DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="system"><Monitor aria-hidden /> {t("shell.theme.system")}</DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
