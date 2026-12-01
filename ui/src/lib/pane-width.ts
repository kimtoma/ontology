/* The width of a resizable pane, kept in localStorage: drag its edge, or use the arrow keys
   on the handle. */

import { useCallback, useState } from "react"

export interface PaneWidth {
  width: number
  min: number
  max: number
  set: (width: number) => void
  reset: () => void
}

const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, Math.round(v)))

function stored(key: string, fallback: number, min: number, max: number): number {
  try {
    const raw = Number(window.localStorage.getItem(key))
    return Number.isFinite(raw) && raw > 0 ? clamp(raw, min, max) : fallback
  } catch {
    return fallback
  }
}

export function usePaneWidth(key: string, fallback: number, min: number, max: number): PaneWidth {
  const [width, setWidth] = useState(() => stored(key, fallback, min, max))
  const set = useCallback((next: number) => {
    const value = clamp(next, min, max)
    setWidth(value)
    try { window.localStorage.setItem(key, String(value)) } catch { /* private mode: not kept */ }
  }, [key, min, max])
  const reset = useCallback(() => {
    setWidth(fallback)
    try { window.localStorage.removeItem(key) } catch { /* nothing kept */ }
  }, [key, fallback])
  return { width, min, max, set, reset }
}
