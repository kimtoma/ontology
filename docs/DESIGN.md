# Design

The web UI (`ui/`) follows the **Geist** design language: a neutral gray canvas, one
high-contrast primary colour (gray-1000), colour only where it carries meaning, thin borders
drawn once, and a small set of materials (radius + shadow) for surfaces that float. The token
values are those of Vercel's public Geist design system; **no Vercel brand assets** (logos,
wordmarks, icons, imagery) are used. The Ontology brand mark (`ui/public/brand/`,
`components/brand-mark.tsx`, see [Brand mark](#brand-mark)) is our own.

All tokens live in one file, `ui/src/index.css`. The canvas code of the graph, which cannot read
CSS variables every frame, takes the same values from `ui/src/lib/geist-colors.ts`; keep the two
in step.

## Principles

- **Gray first.** The page canvas (`SidebarInset`) and sidebar use `background-200`, while
  cards, panels, popovers and the sticky header sit on `background-100` with `gray-1000`
  primary text and `gray-900` secondary text and icons. `background-200` is also used for
  subtle chrome (table footers, segmented tab lists, `SurfaceSwitcher`).
- **Colour means something.** Blue is information and focus, green success, amber warning,
  red danger, purple "special" (documents, related concepts), teal broader/narrower links,
  pink the extra categorical colour. Never use colour as the only signal: every badge also has
  a label or an icon.
- **Draw each border once.** Borders are `gray-400`. A card is outlined by its shadow
  (`shadow-border`), not by a `border` plus a shadow. Lists and tables use one divider per row.
- **Gray, not gray-alpha.** Borders and text use the opaque gray scale; the `gray-alpha`
  scale is for overlays and shadows (and ghost-button hover).
- **Only Geist colours exist.** `index.css` clears Tailwind's default palette
  (`--color-*: initial`), so `bg-gray-100`, `text-amber-900` etc. are Geist steps. There is no
  50 or 950 step; `bg-sky-500` and friends compile to nothing.

## Colour scales

Ten scales, each with steps 100 to 1000, defined for light (`:root`) and dark (`.dark`, set by
next-themes) in sRGB hex, with Display-P3 `oklch()` values where the screen supports them
(`@media (color-gamut: p3)`).

Scales: `background` (100, 200), `gray`, `gray-alpha`, `blue`, `red`, `amber`, `green`,
`teal`, `purple`, `pink`. Every step is a Tailwind colour (`bg-blue-200`, `border-gray-400`,
`text-purple-900`, `ring-amber-500`) and a CSS variable (`var(--ds-blue-200)`).

| Step | Role |
|---|---|
| 100 | Component background |
| 200 | Hover background (also: subtle badge background) |
| 300 | Active background |
| 400 | Default border |
| 500 | Hover border |
| 600 | Active border |
| 700 | High-contrast background (solid fills, chart colours) |
| 800 | Hover high-contrast background |
| 900 | Secondary text and icons; text on a 100/200 tint of the same scale |
| 1000 | Primary text and icons |

Key values (sRGB):

| Token | Light | Dark |
|---|---|---|
| `background-100` | `#ffffff` | `#0a0a0a` |
| `background-200` | `#fafafa` | `#000000` |
| `gray-100` | `#f2f2f2` | `#1a1a1a` |
| `gray-200` | `#ebebeb` | `#1f1f1f` |
| `gray-400` | `#ebebeb` | `#2e2e2e` |
| `gray-500` | `#c9c9c9` | `#454545` |
| `gray-900` | `#4c4c4c` | `#a1a1a1` |
| `gray-1000` | `#171717` | `#ededed` |
| `blue-700` | `#0072f5` | `#0072f5` |
| `red-800` | `#da2f35` | `#d93036` |
| `red-900` | `#cb2a2f` | `#ff6166` |
| `amber-700` | `#ffb224` | `#ffb224` |
| `amber-900` | `#a35200` | `#f2a20d` |
| `green-700` | `#45a557` | `#45a557` |
| `green-900` | `#297a3a` | `#62c073` |

## Semantic tokens

The shadcn/ui components read semantic tokens, which point at the scales:

| Token | Value | Used for |
|---|---|---|
| `background`, `card`, `popover` | `background-100` | Cards, header, panels, menus (page canvas uses `background-200`) |
| `foreground` (and `*-foreground`) | `gray-1000` | Text |
| `primary` / `primary-foreground` | `gray-1000` / `background-100` | Primary button |
| `secondary`, `muted`, `accent` | `gray-100` (hover `gray-200`) | Quiet surfaces, menu item hover |
| `muted-foreground` | `gray-900` | Secondary text, placeholders |
| `border`, `input` | `gray-400` | Borders, input outlines (hover `gray-500`) |
| `ring` | `--ds-focus-color` (`blue-700` light, `blue-900` dark) | Focus |
| `destructive` | `red-900` | Error text, icons and borders (AA in both themes) |
| `destructive-solid` / `destructive-foreground` | `red-800` / white | Destructive button |
| `success` / `success-foreground` | `green-700` / white | Solid success marks (dots, the done step) |
| `warning` | `amber-700` | Solid warning marks |
| `overlay` | `gray-100` (light) / `background-200` (dark) at 80% | Dialog and sheet backdrop |
| `sidebar` | `background-200`, border `gray-400`, hover `gray-100`, active `gray-200` | Sidebar |

Tinted messages use the scale directly: background 100 (banners) or 200 (badges), border 400,
text 900, e.g. `border-amber-400 bg-amber-100 text-amber-900` for a warning banner and
`bg-red-200 text-red-900` for the destructive badge.

## Typography

Fonts: **Geist Sans** and **Geist Mono** (variable, self-hosted from
`@fontsource-variable/geist` and `@fontsource-variable/geist-mono`), with **Pretendard
Variable** as the Korean fallback in its dynamic-subset form (`pretendard`, 92 `unicode-range`
chunks; the browser downloads only the chunks the page's characters need).

```
--font-sans: "Geist Variable", "Geist Fallback", "Geist", "Pretendard Variable", Pretendard, -apple-system, system-ui, sans-serif
--font-mono: "Geist Mono Variable", "Geist Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace
```

Korean prose sets `:lang(ko) { word-break: keep-all; }` so words wrap at word boundaries rather
than mid-syllable. The graph canvas uses the same sans stack (`SANS_STACK` in `lib/geist-colors.ts`).

Type utilities (`@utility` in `index.css`, exact Geist values: size / line height / weight /
letter spacing). `cn()` in `lib/utils.ts` knows they set the font size, so `tailwind-merge`
keeps them next to a text colour.

| Utility | Size / line height | Weight | Tracking |
|---|---|---|---|
| `text-heading-72` | 72 / 72 | 600 | -4.32px |
| `text-heading-64` | 64 / 64 | 600 | -3.84px |
| `text-heading-56` | 56 / 56 | 600 | -3.36px |
| `text-heading-48` | 48 / 56 | 600 | -2.88px |
| `text-heading-40` | 40 / 48 | 600 | -2.4px |
| `text-heading-32` | 32 / 40 | 600 | -1.28px |
| `text-heading-24` | 24 / 32 | 600 | -0.96px |
| `text-heading-20` | 20 / 26 | 600 | -0.4px |
| `text-heading-16` | 16 / 24 | 600 | -0.32px |
| `text-heading-14` | 14 / 20 | 600 | -0.28px |
| `text-label-20` | 20 / 32 | 400 | |
| `text-label-18` | 18 / 20 | 400 | |
| `text-label-16` | 16 / 20 | 400 | |
| `text-label-14`, `-14-mono` | 14 / 20 | 400 | |
| `text-label-13` | 13 / 16 | 400 | |
| `text-label-13-mono` | 13 / 20 | 400 | |
| `text-label-12`, `-12-mono` | 12 / 16 | 400 | |
| `text-copy-24` | 24 / 36 | 400 | |
| `text-copy-20` | 20 / 36 | 400 | |
| `text-copy-18` | 18 / 28 | 400 | |
| `text-copy-16` | 16 / 24 | 400 | |
| `text-copy-14`, `-14-mono` | 14 / 20 | 400 | |
| `text-copy-13`, `-13-mono` | 13 / 18 | 400 | |
| `text-button-16` | 16 / 20 | 500 | |
| `text-button-14` | 14 / 20 | 500 | |
| `text-button-12` | 12 / 16 | 500 | |

Where they are used: page titles `text-heading-24`, dialog titles `text-heading-20`, card and
sheet titles `text-heading-16`, body and descriptions `text-copy-14`, sidebar items and tabs
`text-label-14`, table headers `text-label-13`, badges and small hints `text-label-12`, buttons
`text-button-14` (`-12` for `xs`, `-16` for `lg`), identifiers and code `text-label-12-mono`.

## Materials: radius and shadow

| Material | Radius | Shadow utility | Used by |
|---|---|---|---|
| Base / small | 6px (`rounded-md`) | none (controls have a `gray-400` border); `shadow-border-small` for the active segmented tab | Buttons, inputs, selects, menu items, tabs |
| Medium / large | 12px (`rounded-xl`) | `shadow-border` / `shadow-border-medium` / `shadow-border-large` | Cards |
| Tooltip | 6px | `shadow-tooltip` | Tooltip (inverted: `gray-1000` with `background-100` text) |
| Menu | 12px | `shadow-menu` | Dropdown menu, select content, popover, command list |
| Modal | 12px | `shadow-modal` | Dialog, alert dialog, sheet |
| Fullscreen | 16px (`rounded-2xl`) | `shadow-fullscreen` | Full-screen surfaces |

Radius scale: `rounded-xs` 2px, `rounded-sm` 4px, `rounded-md` 6px (`--radius`), `rounded-lg`
8px, `rounded-xl` 12px, `rounded-2xl` 16px. Tailwind's `shadow-xs`/`sm` map to Geist small,
`shadow-md` to medium, `shadow-lg`/`xl` to large. The shadow strings are copied unchanged from
Geist (`--ds-shadow-*`, light and dark); the border shadows include a 1px `gray-alpha` ring.

## Components

- **Button** (`components/ui/button.tsx`): heights `xs` 24, `sm` 32, `default` 40, `lg` 48
  (icon sizes match). Variants: `default` gray-1000 fill, `outline` (Geist secondary:
  background-100, gray-400 border, hover gray-100), `secondary` gray-100 fill, `ghost`
  (tertiary: hover gray-alpha-200), `destructive` red-800 with white text, `link`.
- **Badge**: subtle, `bg-<scale>-200 text-<scale>-900`; gray by default.
- **Input, textarea, select trigger, native select**: 40px, gray-400 border, hover gray-500,
  focus ring, 6px radius.
- **Tabs**: `default` is a segmented control on background-200 with the active tab raised;
  `line` is the Geist underline (2px gray-1000 under the active tab, one gray-400 rule).
- **Table**: gray-400 row dividers, header in `text-label-13` gray-900, hover background-200.
- **Sidebar**: background-200, gray-400 edge, items `text-label-14` gray-900, hover gray-100,
  active gray-200 with gray-1000 text.
- **Skeleton** gray-100; **switch** gray-1000 when on, gray-500 when off.

## Shell and surfaces

- **Canvas and cards**: `SidebarInset` uses `bg-background-200`; standard pages sit in
  `mx-auto max-w-[1200px]` with `bg-background-100` cards (`shadow-border`). Full-bleed canvases
  (`/graph` and `/playground`) span edge to edge under the `h-14` sticky header
  (`h-[calc(100svh-3.5rem)]`).
- **Surface switcher**: `SurfaceSwitcher` (`Workspace` ↔ `Authority`) sits under the project
  switcher in the sidebar header as a `background-200` segmented control with an elevated
  `background-100` active pill (`shadow-border-small`); when the sidebar collapses to icons,
  it is replaced by an icon entry in the menu.
- **Header search (`⌘K`)**: the sticky `h-14` header (`bg-background-100/95` with a `gray-400`
  bottom hairline) places a visible search button (`#cmd-trigger`, `⌘K` badge) next to the
  status badge; clicking it or pressing `⌘K`/`Ctrl+K` opens the command menu with live concept
  search.
- **Deployment footer**: `ServiceFooter` at the foot of the sidebar displays the active host and
  version, adding `"local only"` only when served on localhost without accounts or configured
  remote (Tailscale) hosts.

## Focus

Every interactive element shows the Geist focus ring on `:focus-visible`: a 2px gap in the
page colour, then 2px of the focus colour (`--ds-focus-ring: 0 0 0 2px var(--ds-background-100),
0 0 0 4px var(--ds-focus-color)`). Use the `focus-visible:focus-ring` utility (including on
dialog and sheet close buttons); do not combine it with `ring-*` focus styles.

## Iconography

Icons are [lucide](https://lucide.dev) (`lucide-react`, ISC), 16px by default inside controls,
`gray-900` when secondary and `gray-1000` when primary. The Geist icon set is not used (its
licence is not stated).

## Brand mark

Concept 7-O1 "Two-half O": two halves close into one O and continue as one stem. The left half
is the structured data (tables), the right half the documents, the stem the one merged,
continuously updated ontology.

Geometry, on a 24-unit grid, stroke-based with round caps (stroke width 2.2):

| Part | Path | Colour |
|---|---|---|
| Left half (tables) | `M12 3A7 7 0 0 0 12 17` | foreground: `gray-1000` (#171717 light, #ededed dark) |
| Right half (documents) | `M12 3A7 7 0 0 1 12 17` | accent: `blue-700` (#0072f5, both themes) |
| Stem (the ontology) | `M12 17v4.5` | foreground |

Draw them in that order (the stem's cap closes the bottom of the O). The drawn mark spans x
4.9-19.1, y 1.9-22.6, so its centre is (12, 12.25): the in-app SVG uses `viewBox="0 0.25 24 24"`
and every icon centres the mark on that point. In the UI the colours are `--brand-fg` and
`--brand-accent` (`index.css`, defined for both themes). On hover, or keyboard focus of the
link around it, the accent half rotates once, 360 degrees about the O's centre (12, 10) in
700 ms: the update loop. `prefers-reduced-motion` turns it off.

- **Minimum size 16px.** At favicon sizes (16-48px) the stroke is 2.4 so the O does not thin
  out; everywhere else 2.2.
- **Clear space: 2 grid units** on every side of the drawn mark (at 24px, 2px); nothing else
  enters it.
- **Do not recolour the halves.** The left half and the stem are always the foreground colour
  of the surface (`gray-1000`, or #ededed on the dark tile), the right half always `blue-700`.
  Do not swap them, tint them with another scale, or add outlines, gradients or shadows. On a
  surface where `blue-700` does not reach 3:1 (it is 4.44:1 on white and 4.45:1 on #0a0a0a), use
  the tile.
- **Tile**: `#0a0a0a` (dark `background-100`) with the dark-theme colours. Favicons (PNG/ICO)
  use a rounded tile (radius 22%, mark 80% of the height) because a transparent #171717 mark is
  1.09:1 on a dark tab strip (#1f1f1f); `favicon.svg` stays transparent and switches its
  foreground with `prefers-color-scheme`. App icons are full-bleed (apple-touch 60%, 192/512
  56%, inside the maskable safe circle).

All static files are generated by `scripts/brand_assets.py` (see "Brand assets" in the
README); change the geometry there and in `components/brand-mark.tsx` together.

## Charts and the graph

The graph (`lib/graph-data.ts` `graphColors(theme)`) is coloured from the same scales, with a
light and a dark set chosen by the page theme (next-themes):

| Mark | Colour |
|---|---|
| Structured Term / document concept / aligned Term / source document | `blue-700` / `purple-700` / `amber-700` / `gray-700` |
| Ring around aligned Terms | `amber-800` |
| Type mode: term, entity, metric, attribute, process, rule, other, folded, document | blue, green, amber, teal, purple, red, gray (700), pink-700, gray-600 |
| Source mode (in source order) | blue, green, amber, purple, red, teal, pink (700), then blue, green, purple (900) |
| Alignment link `same` / `broader`, `narrower` / `related` | `green-700` / `teal-700` / `purple-700` |
| Evidence link | `amber-900` |
| Canvas, dimmed nodes, plain links, labels | `background-100`, `gray-500`, `gray-alpha-600`, `gray-1000` |

Step 700 is the solid chart colour of every scale; the legend uses the same values (dots) and
token classes (`border-green-700`, ...) for the link key.

The Explore view (Cytoscape, `components/graph/explore-canvas.tsx`) uses the same node colours
and draws links per relation chip: document relation `gray-500`, foreign key `gray-700` with an
arrow, broader/narrower `teal-700` (arrow for subClassOf), related `purple-700` dashed, same
`green-700` dashed, evidence `amber-900` dotted. The center node has a 3px `gray-1000` ring;
labels are Geist Sans 12px with a `background-100` outline. A legend filter draws nodes at 14%
opacity, a selection fades everything outside its neighbourhood to 18%.

## Accessibility

Body text is at least `gray-900` on `background-100`/`background-200` (placeholders included;
Geist's `gray-700` placeholder is 3.23:1 in light, so it is not used). WCAG 2.x contrast
ratios of the pairs the UI uses (computed from the sRGB values above; AA needs 4.5:1 for text
and 3:1 for icons and focus indicators):

| Pair | Tokens | Light | Dark |
|---|---|---|---|
| Body text | `gray-1000` on `background-100` | 17.93 | 16.91 |
| Body text on subtle surface | `gray-1000` on `background-200` | 17.18 | 17.94 |
| Secondary text | `gray-900` on `background-100` | 8.59 | 7.66 |
| Secondary text on sidebar | `gray-900` on `background-200` | 8.23 | 8.13 |
| Secondary text on muted | `gray-900` on `gray-100` | 7.67 | 6.74 |
| Active sidebar item | `gray-1000` on `gray-200` | 15.04 | 14.08 |
| Primary button, tooltip | `background-100` on `gray-1000` | 17.93 | 16.91 |
| Destructive button | white on `red-800` | 4.73 | 4.74 |
| Destructive text | `red-900` on `background-100` | 5.37 | 6.74 |
| Error badge | `red-900` on `red-200` | 4.69 | 5.42 |
| Success status | `green-900` on `green-100` | 5.00 | 7.43 |
| Warning banner | `amber-900` on `amber-100` | 5.20 | 8.12 |
| Info badge | `blue-900` on `blue-100` | 4.92 | 6.86 |
| Special badge | `purple-900` on `purple-100` | 6.93 | 6.00 |
| Teal badge | `teal-900` on `teal-100` | 4.96 | 8.02 |
| Pink badge | `pink-900` on `pink-100` | 5.05 | 5.75 |
| Focus ring (non-text) | `blue-700` / `blue-900` on `background-100` | 4.44 | 7.92 |
| Success check (icon only) | white on `green-700` | 3.10 | 3.10 |

`red-800` as *text* would be 4.17:1 in dark, which is why the `destructive` token is
`red-900` and `red-800` is kept for the solid button. White on `green-700` (3.10:1) is used for
the check icon of a finished step only, never for text.

## Font licensing

| Font | Package | Licence |
|---|---|---|
| Geist Sans, Geist Mono | `@fontsource-variable/geist`, `@fontsource-variable/geist-mono` | SIL Open Font License 1.1 |
| Pretendard Variable | `pretendard` | SIL Open Font License 1.1 |

The fonts are bundled into `ontology/web/static/dist/assets/` and served from `/ui/assets/`
(`font/woff2`, cached as immutable). Their licence texts are in
[`licenses/ui-bundle.md`](licenses/ui-bundle.md).
