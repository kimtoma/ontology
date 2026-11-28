/* The brand mark (concept 6D "Daylight Orbit"): an open ring with a satellite in its gap.
   Inline SVG so it follows the theme: the colours are the --brand-ring/--brand-sat CSS
   variables (src/index.css). On hover (of the mark or the link around it) the satellite
   steps out of the gap once; prefers-reduced-motion turns that off. The static files
   (favicons, app icons, link-preview image) live in public/brand/. */

import { cn } from "@/lib/utils"

export function BrandMark({ size = 24, title, className }: {
  size?: number
  /** Accessible name; without one the mark is decorative (aria-hidden). */
  title?: string
  className?: string
}) {
  const label = title ? { role: "img", "aria-label": title } : { "aria-hidden": true as const }
  return (
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="15 14 72 72" width={size} height={size}
         focusable="false" overflow="visible" className={cn("brand-mark shrink-0", className)} {...label}>
      {title && <title>{title}</title>}
      <path className="brand-ring" d="M72.38 65.1 A27 27 0 1 1 72.38 34.9" fill="none"
            stroke="var(--brand-ring)" strokeWidth="9.72" strokeLinecap="round" />
      <circle className="brand-sat" cx="77" cy="50" r="8.64" fill="var(--brand-sat)" />
    </svg>
  )
}
