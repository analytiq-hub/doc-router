import type { ComponentProps } from 'react'
import { Link } from 'react-router-dom'

import { buttonVariants } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/** A link to another page, styled as a link and **selectable**: its text can be selected and copied (a case
 * number, a document name), which a plain button's label cannot. Three things make that work:
 * - the text is selectable (the button style's `select-none` is overridden);
 * - the link is not draggable, because a browser starts dragging a link's URL when the mouse goes down on
 *   its text, and the text could not be dragged over to select it;
 * - releasing the mouse after selecting text in the link does not follow the link (the selection is kept for
 *   Ctrl+C); an ordinary click, which collapses any selection first, still does.
 * `inline` (the default) drops the button's height and padding, for text in a cell or a line. */
export function TextLink({
  className,
  inline = true,
  onClick,
  ...props
}: ComponentProps<typeof Link> & { inline?: boolean }) {
  return (
    <Link
      draggable={false}
      className={cn(buttonVariants({ variant: 'link' }), inline && 'h-auto p-0', className)}
      onClick={(event) => {
        onClick?.(event)
        const selection = window.getSelection()
        if (selection && !selection.isCollapsed && event.currentTarget.contains(selection.anchorNode)) {
          event.preventDefault() // the user selected this text to copy it, not to open the page
        }
      }}
      {...props}
    />
  )
}
