import { useEffect, useMemo, useState } from 'react'

import { DocRouterTeamApi } from '@/utils/api'

export interface TeamLlmModels {
  /** Models the team can use (null until loaded, or if loading failed). */
  enabledModels: string[] | null
  /** Model used instead of a prompt's model that is not enabled, and for prompts without a model. */
  defaultModel: string | null
}

/** The team's enabled LLM models and its default model (GET /v0/teams/{team}/llm/models). */
export function useTeamLlmModels(teamId: string): TeamLlmModels {
  const api = useMemo(() => new DocRouterTeamApi(teamId), [teamId])
  const [state, setState] = useState<TeamLlmModels>({ enabledModels: null, defaultModel: null })

  useEffect(() => {
    let cancelled = false
    api
      .listLLMModels({ excludeEmbeddings: true })
      .then((r) => {
        if (!cancelled) setState({ enabledModels: r.models, defaultModel: r.default_model ?? null })
      })
      .catch(() => {
        if (!cancelled) setState({ enabledModels: null, defaultModel: null })
      })
    return () => {
      cancelled = true
    }
  }, [api])

  return state
}

const BEDROCK_PREFIXES = ['global.', 'us-gov.', 'us.', 'eu.', 'apac.', 'jp.', 'au.', 'ca.']

/** The catalog name for a Bedrock model saved with a region prefix (``us.anthropic.claude-sonnet-4-6``,
 * from before the IDs were computed from the Bedrock region), when that catalog name is enabled. */
export function catalogModel(model: string | null | undefined, enabledModels: string[] | null): string | null | undefined {
  if (!model || !enabledModels || enabledModels.includes(model)) return model
  for (const prefix of BEDROCK_PREFIXES) {
    if (model.startsWith(prefix) && enabledModels.includes(model.slice(prefix.length))) return model.slice(prefix.length)
  }
  return model
}

/** True when the prompt's model is set and enabled (unknown while the list is not loaded). */
export function isPromptModelUsable(model: string | null | undefined, enabledModels: string[] | null): boolean {
  if (!model) return false
  return enabledModels === null || enabledModels.includes(catalogModel(model, enabledModels) as string)
}
