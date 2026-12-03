/**
 * A pane that zooms and pans a drawing of `width` × `height` (at scale 1).
 * It fits the pane at first, within [GRAPH_MIN_SCALE, 1], so labels stay
 * readable; below that the pane scrolls. "+", "−", and "Fit" zoom, and a drag
 * scrolls. Taken out of the Messages Graph (issue #46, P1-14) for the
 * Subagents Graph; the Messages Graph behaves as before.
 *
 * `children` gets the scale and `guardClick`, which drops a click that ends
 * a drag of more than 3 px.
 */
import { useCallback, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { GRAPH_MIN_SCALE, GRAPH_ZOOM_MAX, GRAPH_ZOOM_MIN } from '@/components/messages/model'

export interface ZoomPanView {
  scale: number
  guardClick: (fn: () => void) => () => void
}

interface ZoomPanPaneProps {
  width: number
  height: number
  testId?: string
  children: (view: ZoomPanView) => ReactNode
}

const BTN =
  'h-6 min-w-6 rounded border border-zinc-300 bg-white px-1.5 text-xs hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-900 dark:hover:bg-zinc-800'

export function ZoomPanPane({ width, height, testId, children }: ZoomPanPaneProps) {
  const boxRef = useRef<HTMLDivElement>(null)
  const [scale, setScale] = useState(1)
  const fit = useCallback(() => {
    const box = boxRef.current
    const w = box?.clientWidth || width
    const h = box?.clientHeight || height
    setScale(Math.min(1, Math.max(GRAPH_MIN_SCALE, Math.min(w / width, h / height))))
    box?.scrollTo?.(0, 0) // jsdom has no Element.scrollTo
  }, [width, height])
  useLayoutEffect(() => {
    fit()
  }, [fit])
  const zoom = (f: number) => setScale((s) => Math.min(GRAPH_ZOOM_MAX, Math.max(GRAPH_ZOOM_MIN, s * f)))

  // A drag scrolls the pane. A drag of more than 3 px is no click.
  const drag = useRef<{ px: number; py: number; left: number; top: number } | null>(null)
  const dragged = useRef(false)
  const onPointerDown = (e: React.PointerEvent) => {
    const box = boxRef.current
    if (!box) return
    drag.current = { px: e.clientX, py: e.clientY, left: box.scrollLeft, top: box.scrollTop }
    dragged.current = false
  }
  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current
    const box = boxRef.current
    if (!d || !box) return
    const dx = e.clientX - d.px
    const dy = e.clientY - d.py
    if (Math.abs(dx) + Math.abs(dy) > 3) dragged.current = true
    box.scrollLeft = d.left - dx
    box.scrollTop = d.top - dy
  }
  const endDrag = () => {
    drag.current = null
  }
  const guardClick = (fn: () => void) => () => {
    if (!dragged.current) fn()
  }

  return (
    <div data-testid={testId} className="relative h-full">
      <div className="absolute right-4 top-2 z-10 flex gap-1">
        <button type="button" className={BTN} aria-label="Zoom in" onClick={() => zoom(1.25)}>
          +
        </button>
        <button type="button" className={BTN} aria-label="Zoom out" onClick={() => zoom(0.8)}>
          −
        </button>
        <button type="button" className={BTN} onClick={fit}>
          Fit
        </button>
      </div>
      <div
        ref={boxRef}
        className="h-full cursor-grab select-none overflow-auto active:cursor-grabbing"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endDrag}
        onPointerLeave={endDrag}
      >
        {children({ scale, guardClick })}
      </div>
    </div>
  )
}
