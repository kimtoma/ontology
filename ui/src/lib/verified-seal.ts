/* The person-confirmed seal for canvases (Cytoscape, the 2D and 3D force graphs): the same
   shape as components/verified-badge.tsx, as an SVG data URI or drawn on a 2D context. */

import type { Contributor, Contributors, HumanVerified } from "@/lib/api"

export const SEAL_PATH = "M3.85 8.62a4 4 0 0 1 4.78-4.77 4 4 0 0 1 6.74 0 4 4 0 0 1 4.78 4.78 4 4 0 0 1 0 6.74 4 4 0 0 1-4.77 4.78 4 4 0 0 1-6.75 0 4 4 0 0 1-4.78-4.77 4 4 0 0 1 0-6.76Z"
export const TICK_PATH = "m9 12 2 2 4-4"

export type SealState = "yes" | "stale"

/** What a node draws: a held confirmation, one that needs another look, or nothing. */
export const sealState = (mark: HumanVerified | null | undefined): SealState | undefined =>
  (mark ? (mark.stale ? "stale" : "yes") : undefined)

export interface SealColors { blue: string; background: string; gray: string }

/** The seal as an SVG string: blue and filled, or a dashed gray outline when stale. */
export function sealSvg(state: SealState, c: SealColors): string {
  const shape = state === "yes"
    ? `<path d="${SEAL_PATH}" fill="${c.blue}"/><path d="${TICK_PATH}" fill="none" stroke="${c.background}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>`
    : `<path d="${SEAL_PATH}" fill="${c.background}" stroke="${c.gray}" stroke-width="1.6" stroke-dasharray="2.5 2"/><path d="${TICK_PATH}" fill="none" stroke="${c.gray}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>`
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="48" height="48">${shape}</svg>`
}

export const sealUri = (state: SealState, c: SealColors): string =>
  `data:image/svg+xml;utf8,${encodeURIComponent(sealSvg(state, c))}`

/** Draw the seal centred on (*x*, *y*), *size* units wide, on a 2D canvas. */
export function drawSeal(ctx: CanvasRenderingContext2D, x: number, y: number, size: number,
                         state: SealState, c: SealColors): void {
  const k = size / 24
  ctx.save()
  ctx.translate(x - size / 2, y - size / 2)
  ctx.scale(k, k)
  const seal = new Path2D(SEAL_PATH)
  const tick = new Path2D(TICK_PATH)
  ctx.lineCap = "round"
  ctx.lineJoin = "round"
  if (state === "yes") {
    ctx.fillStyle = c.blue
    ctx.fill(seal)
    ctx.strokeStyle = c.background
  } else {
    ctx.fillStyle = c.background
    ctx.fill(seal)
    ctx.strokeStyle = c.gray
    ctx.lineWidth = 1.6
    ctx.setLineDash([2.5, 2])
    ctx.stroke(seal)
    ctx.setLineDash([])
  }
  ctx.lineWidth = 2.2
  ctx.stroke(tick)
  ctx.restore()
}

/** The name a confirmation shows (`by` is an opaque id, never shown). */
export const verifiedWho = (mark: HumanVerified): string | null => mark.by_name || null

/** "12/31" style day for the second line (the full date is in the tooltip). */
export function shortDay(iso: string | null | undefined): string {
  if (!iso) return ""
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? "" : `${d.getMonth() + 1}/${d.getDate()}`
}

/** A confirmation that still holds (a stale one counts as the model's evidence). */
export const isConfirmed = (mark: HumanVerified | null | undefined): boolean => !!mark && !mark.stale

/** The initial in the round mark of a person. */
export const initialOf = (name: string): string => (name.trim()[0] ?? "?").toUpperCase()

/** One person of the `/contributors` answer, by their id or (owners) sign-in address. */
export function findContributor(data: Contributors | undefined, actor: string): Contributor | undefined {
  const key = actor.toLowerCase()
  return data?.people.find((p) => p.actor.toLowerCase() === key || p.email?.toLowerCase() === key)
}

/** Confirmed chips by who confirmed them, most first: "Confirmed: A 9 · B 3". Chips nobody
    is named for (accounts off) count under `null`. */
export function confirmersOf(marks: (HumanVerified | null | undefined)[]): { name: string | null; expert: boolean; count: number }[] {
  const by = new Map<string, { name: string | null; expert: boolean; count: number }>()
  for (const mark of marks) {
    if (!mark || mark.stale) continue
    const key = mark.by ?? ""
    const row = by.get(key) ?? { name: verifiedWho(mark), expert: false, count: 0 }
    row.count += 1
    row.expert = row.expert || mark.expert
    by.set(key, row)
  }
  return [...by.values()].sort((a, b) => b.count - a.count || (a.name ?? "").localeCompare(b.name ?? ""))
}
