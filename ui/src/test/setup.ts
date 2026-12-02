import "@testing-library/jest-dom/vitest"
import { cleanup } from "@testing-library/react"
import { toast } from "sonner"

import { setLang } from "@/i18n/core"

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  // every test starts in English with no remembered choice
  setLang("en", false)
  try { localStorage.clear() } catch { /* jsdom without storage */ }
  window.history.replaceState(null, "", "/")
  // sonner keeps toasts in a module store and replays them to the next <Toaster>; the sidebar
  // remembers its collapsed state in a cookie: neither may leak into the next test
  toast.dismiss()
  document.cookie = "sidebar_state=; path=/; max-age=0"
})

// jsdom lacks these; Radix/sonner touch them
window.matchMedia ??= ((query: string) => ({
  matches: false, media: query, onchange: null,
  addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  dispatchEvent: () => false,
})) as unknown as typeof window.matchMedia
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver
Element.prototype.scrollIntoView ??= function () {}
Element.prototype.hasPointerCapture ??= () => false
