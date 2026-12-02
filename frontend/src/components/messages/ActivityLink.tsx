/**
 * A link into /activity that keeps the Conversation List's parameters
 * (activity-url.md §3). The href is built again on click, from
 * `window.location`: the scope pin changes the URL with `replaceState`,
 * which re-renders nothing.
 */
import type { MouseEvent } from 'react'
import { Link, useLocation, useNavigate, type LinkProps } from 'react-router'
import { buildActivityHref, type ActivityState } from '@/lib/activityUrl'

type ActivityLinkProps = Omit<LinkProps, 'to'> & { to: Partial<ActivityState> }

export function ActivityLink({ to, onClick, ...rest }: ActivityLinkProps) {
  const navigate = useNavigate()
  useLocation() // re-render on a route change, so the href stays current
  const handleClick = (e: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(e)
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
    e.preventDefault()
    navigate(buildActivityHref(to))
  }
  return <Link {...rest} to={buildActivityHref(to)} onClick={handleClick} />
}
