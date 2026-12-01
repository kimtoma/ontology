/* Keeping the keyboard focus across a language switch. The switch re-mounts the tree, so the
   control that made it is gone; the same control of the new tree takes the focus back. */

import { useEffect, type RefObject } from "react"

/** Set (to the time of the switch) before the switch re-mounts the tree. A control that mounts
    much later (the mobile sidebar sheet closes on the re-mount and opens again some time
    after) does not take the focus. */
let refocusAt = 0
const REFOCUS_MS = 2000

/** Call right before a language switch: the control that mounts next takes the focus. */
export function noteLangSwitch() { refocusAt = Date.now() }

/** Focuses *target* when it mounts right after a language switch. A hook whose control is not
    rendered (no element) leaves the request for the one that is. */
export function useRefocusAfterLangSwitch(target: RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!target.current) return
    if (refocusAt && Date.now() - refocusAt < REFOCUS_MS) target.current.focus()
    refocusAt = 0
  }, [target])
}
