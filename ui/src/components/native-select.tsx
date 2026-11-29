/* A native <select> styled like the inputs: keyboard, screen readers and phones handle it
   natively (role pickers in the members and audit pages). */

import type { ComponentProps } from "react"

import { cn } from "@/lib/utils"

export function NativeSelect({ className, ...props }: ComponentProps<"select">) {
  return (
    <select
      className={cn(
        "h-10 w-full min-w-0 rounded-md border border-gray-400 bg-background-100 px-2.5 py-1 text-copy-14 outline-none hover:border-gray-500",
        "focus-visible:focus-ring",
        "disabled:cursor-not-allowed disabled:opacity-50 [&>option]:bg-popover [&>option]:text-popover-foreground",
        className)}
      {...props}
    />
  )
}
