'use client'

import { Copy } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { copyToClipboard } from '@/utils/clipboard'

/**
 * Shown after creating an invitation that was not emailed (email is not configured, Phase 1a):
 * the admin copies the link and shares it themselves.
 */
export function InvitationLinkDialog({
  email,
  url,
  onClose,
}: {
  email: string
  url: string | null
  onClose: () => void
}) {
  return (
    <Dialog open={Boolean(url)} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Share the invitation link</DialogTitle>
          <DialogDescription>
            Email is not set up, so no invitation email was sent to {email}. Send them this link
            yourself. It expires in 24 hours.
          </DialogDescription>
        </DialogHeader>
        <div className="flex items-center gap-2 rounded-md bg-muted p-3">
          <p className="min-w-0 flex-1 font-mono text-xs leading-relaxed break-all [overflow-wrap:anywhere]">
            {url}
          </p>
          <Button
            type="button"
            variant="outline"
            size="icon-sm"
            className="shrink-0"
            aria-label="Copy invitation link"
            onClick={() => {
              if (!url) return
              void copyToClipboard(url).then(() => toast.success('Invitation link copied'))
            }}
          >
            <Copy className="size-4" />
          </Button>
        </div>
        <DialogFooter>
          <Button type="button" onClick={onClose}>
            Done
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
