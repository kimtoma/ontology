import * as React from "react"
import { cva, type VariantProps } from "class-variance-authority"
import { cn } from "@/lib/utils"
import { Slot } from "radix-ui"

const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 rounded-md border border-transparent text-button-14 whitespace-nowrap transition-[color,background-color,border-color,box-shadow] outline-none focus-visible:focus-ring disabled:pointer-events-none disabled:bg-gray-100 disabled:text-gray-700 disabled:shadow-[inset_0_0_0_1px_var(--ds-gray-400)] aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        default: "bg-gray-1000 text-background-100 hover:bg-gray-1000/90",
        destructive:
          "bg-destructive-solid text-destructive-foreground hover:bg-red-900",
        outline:
          "border border-gray-400 bg-background-100 text-gray-1000 hover:border-gray-500 hover:bg-gray-100",
        secondary:
          "bg-gray-100 text-gray-1000 hover:bg-gray-200",
        ghost:
          "text-gray-1000 hover:bg-gray-alpha-200 disabled:bg-transparent disabled:shadow-none",
        link: "text-gray-1000 underline-offset-4 hover:underline disabled:bg-transparent disabled:shadow-none",
      },
      size: {
        default: "h-10 px-3 has-[>svg]:px-2.5",
        xs: "h-6 gap-1 rounded-md px-1.5 text-button-12 has-[>svg]:px-1 [&_svg:not([class*='size-'])]:size-3",
        sm: "h-8 gap-1.5 rounded-md px-2.5 has-[>svg]:px-2",
        lg: "h-12 rounded-lg px-3.5 text-button-16 has-[>svg]:px-3",
        icon: "size-10",
        "icon-xs": "size-6 rounded-md [&_svg:not([class*='size-'])]:size-3",
        "icon-sm": "size-8",
        "icon-lg": "size-12 rounded-lg",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

function Button({
  className,
  variant = "default",
  size = "default",
  asChild = false,
  ...props
}: React.ComponentProps<"button"> &
  VariantProps<typeof buttonVariants> & {
    asChild?: boolean
  }) {
  const Comp = asChild ? Slot.Root : "button"

  return (
    <Comp
      data-slot="button"
      data-variant={variant}
      data-size={size}
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  )
}

export { Button, buttonVariants }
