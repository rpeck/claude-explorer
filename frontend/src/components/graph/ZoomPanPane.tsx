/**
 * A pane that zooms and pans a drawing of `width` × `height` (at scale 1).
 * It fits the pane at first, within [GRAPH_MIN_SCALE, 1], so labels stay
 * readable; below that the pane scrolls. "+", "−", and "Fit" zoom, and a drag
 * scrolls. Taken out of the Messages Graph (issue #46, P1-14) for the
 * Subagents Graph; the Messages Graph behaves as before. It fits again
 * when the drawing changes size; `keepView` prevents that after a focus.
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
  /** What the pane draws: each drawing has its own zoom and pan. */
  drawing?: string
  /** The drawing is one that comes back: give it its zoom and pan again, and do not fit it. */
  keepView?: boolean
  children: (view: ZoomPanView) => ReactNode
}

const BTN =
  'h-6 min-w-6 rounded border border-zinc-300 bg-white px-1.5 text-xs hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-900 dark:hover:bg-zinc-800'

export function ZoomPanPane({ width, height, testId, drawing = '', keepView = false, children }: ZoomPanPaneProps) {
  const boxRef = useRef<HTMLDivElement>(null)
  const [scales, setScales] = useState<Record<string, number>>({})
  const scale = scales[drawing] ?? 1
  const pans = useRef(new Map<string, { left: number; top: number }>())
  const shown = useRef(drawing)
  const fit = useCallback(() => {
    const box = boxRef.current
    const w = box?.clientWidth || width
    const h = box?.clientHeight || height
    const fitted = Math.min(1, Math.max(GRAPH_MIN_SCALE, Math.min(w / width, h / height)))
    setScales((all) => ({ ...all, [drawing]: fitted }))
    pans.current.set(drawing, { left: 0, top: 0 })
    box?.scrollTo?.(0, 0) // jsdom has no Element.scrollTo
  }, [width, height, drawing])
  useLayoutEffect(() => {
    const box = boxRef.current
    const pan = pans.current.get(drawing)
    if (!keepView || !pan) fit()
    else if (box && shown.current !== drawing) {
      box.scrollLeft = pan.left
      box.scrollTop = pan.top
    }
    shown.current = drawing
  }, [fit, drawing, keepView])
  const zoom = (f: number) =>
    setScales((all) => ({ ...all, [drawing]: Math.min(GRAPH_ZOOM_MAX, Math.max(GRAPH_ZOOM_MIN, (all[drawing] ?? 1) * f)) }))
  const onScroll = (e: React.UIEvent<HTMLDivElement>) => {
    pans.current.set(drawing, { left: e.currentTarget.scrollLeft, top: e.currentTarget.scrollTop })
  }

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
        onScroll={onScroll}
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
