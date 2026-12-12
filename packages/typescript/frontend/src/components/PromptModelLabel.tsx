import React from 'react'

import { Badge } from '@/components/ui/badge'
import { isPromptModelUsable } from '@/hooks/useOrgLlmModels'

/**
 * A prompt's model; when it is not enabled (or not set), a badge says the default model is used.
 * `compact` (table cells): only the badge is shown, the prompt's model is in the tooltip.
 */
const PromptModelLabel: React.FC<{
  model: string | null | undefined
  enabledModels: string[] | null
  defaultModel: string | null
  compact?: boolean
}> = ({ model, enabledModels, defaultModel, compact = false }) => {
  if (isPromptModelUsable(model, enabledModels)) {
    return <span className="truncate text-sm text-muted-foreground">{model}</span>
  }
  const title = model
    ? `${model} is not enabled; runs use the default model${defaultModel ? ` (${defaultModel})` : ''}.`
    : `No model set; runs use the default model${defaultModel ? ` (${defaultModel})` : ''}.`
  return (
    <span className="inline-flex min-w-0 max-w-full flex-wrap items-center gap-1.5" title={title} data-testid="prompt-model-default-badge">
      {model && !compact ? <span className="text-sm text-muted-foreground line-through">{model}</span> : null}
      <Badge variant="secondary" className="min-w-0 max-w-full truncate font-normal">
        {defaultModel ? `Default: ${defaultModel}` : 'No model enabled'}
      </Badge>
    </span>
  )
}

export default PromptModelLabel
