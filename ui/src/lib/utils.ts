import { clsx, type ClassValue } from "clsx"
import { extendTailwindMerge } from "tailwind-merge"

/* The Geist type utilities (text-copy-14, text-label-13-mono, ... in index.css) set the font
   size, so they must not be mistaken for text colours (twMerge would drop one of the two). The
   Geist shadows (shadow-menu, ...) are shadows, not shadow colours. */
const GEIST_TYPE = /^(heading|label|copy|button)-\d+(-mono)?$/
const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      shadow: ["border", "border-small", "border-medium", "border-large", "tooltip", "menu", "modal", "fullscreen", "focus"],
    },
    classGroups: {
      "font-size": [{ text: [(value: string) => GEIST_TYPE.test(value)] }],
    },
  },
})

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}
