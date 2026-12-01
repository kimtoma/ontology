/* The draggable edge of a playground pane (wide screens only): drag to resize, arrow keys
   move it by 16 px, double-click or Home puts the default width back. */

import { useRef, type KeyboardEvent, type PointerEvent } from "react"

import type { PaneWidth } from "@/lib/pane-width"
import { cn } from "@/lib/utils"

const STEP = 16

/** *edge*: the side of the pane the handle sits on (`right`: the pane is on the left, so
    dragging right widens it). */
export function ResizeHandle({ pane, edge, label, id }: { pane: PaneWidth; edge: "left" | "right"; label: string; id: string }) {
  const start = useRef<{ x: number; width: number } | null>(null)
  const sign = edge === "right" ? 1 : -1
  const down = (e: PointerEvent<HTMLDivElement>) => {
    // from the width on screen: the layout may hold the pane narrower than the kept width
    const shown = e.currentTarget.parentElement?.getBoundingClientRect().width
    start.current = { x: e.clientX, width: shown || pane.width }
    e.currentTarget.setPointerCapture?.(e.pointerId)
    e.preventDefault()
  }
  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (start.current) pane.set(start.current.width + sign * (e.clientX - start.current.x))
  }
  const up = () => { start.current = null }
  const key = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      pane.set(pane.width + sign * (e.key === "ArrowRight" ? STEP : -STEP))
      e.preventDefault()
    } else if (e.key === "Home") {
      pane.reset()
      e.preventDefault()
    }
  }
  return (
    <div role="separator" aria-orientation="vertical" aria-label={label} tabIndex={0} id={id}
         aria-valuenow={pane.width} aria-valuemin={pane.min} aria-valuemax={pane.max}
         onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
         onDoubleClick={pane.reset} onKeyDown={key}
         className={cn("absolute inset-y-0 z-30 hidden w-1.5 cursor-col-resize touch-none outline-none select-none lg:block",
                       "after:absolute after:inset-y-0 after:left-1/2 after:w-px after:-translate-x-1/2 after:bg-transparent",
                       "hover:after:w-0.5 hover:after:bg-primary/50 focus-visible:after:w-0.5 focus-visible:after:bg-primary",
                       edge === "right" ? "-right-[3px]" : "-left-[3px]")} />
  )
}
