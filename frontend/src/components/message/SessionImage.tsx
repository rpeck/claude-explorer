/**
 * D1: the placeholder of a remote image that did not load, and the `<img>`
 * that every plain render site of a session image uses. The rule itself is
 * in `remoteImages.ts`. UX.md → "Machines" → "Remote images".
 */
import type { ImgHTMLAttributes } from 'react'
import { ImageOff } from 'lucide-react'
import { cn } from '@/lib/utils'
import { decideSessionImage, isHttpUrl, type RemoteImageMode } from './remoteImages'

/** Inline (`<span>` only), so it is valid inside a Markdown `<p>`. */
export function RemoteImagePlaceholder({ url, host, className }: {
  url: string
  host: string
  className?: string
}) {
  return (
    <span
      data-testid="remote-image-blocked"
      className={cn(
        'my-2 inline-flex flex-wrap items-center gap-2 rounded-md border border-dashed border-zinc-300 bg-zinc-50 px-3 py-2 text-xs text-zinc-500',
        'dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-400',
        className,
      )}
      title="This session comes from another machine. Settings can load its remote images."
    >
      <ImageOff className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span>Remote image not loaded ({host})</span>
      {isHttpUrl(url) && (
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          className="text-blue-600 underline dark:text-blue-400"
        >
          Open in a new tab
        </a>
      )}
    </span>
  )
}

type SessionImageProps = Omit<ImgHTMLAttributes<HTMLImageElement>, 'src' | 'srcSet' | 'referrerPolicy'> & {
  src: string | null | undefined
  alt: string
  remoteImages: RemoteImageMode
}

/** An `<img>` of a session, or the placeholder, or nothing for a source
 *  that may not be an image (for example `javascript:`). */
export function SessionImage({ src, alt, remoteImages, ...rest }: SessionImageProps) {
  const decision = decideSessionImage(src, remoteImages)
  if (decision.kind === 'blocked') return <RemoteImagePlaceholder url={decision.url} host={decision.host} />
  if (decision.kind === 'none') return null
  return <img {...rest} src={decision.src} alt={alt} referrerPolicy={decision.referrerPolicy} />
}
