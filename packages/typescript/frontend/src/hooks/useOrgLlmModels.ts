import { useEffect, useMemo, useState } from 'react'

import { DocRouterOrgApi } from '@/utils/api'

export interface OrgLlmModels {
  /** Models the organization can use (null until loaded, or if loading failed). */
  enabledModels: string[] | null
  /** Model used instead of a prompt's model that is not enabled, and for prompts without a model. */
  defaultModel: string | null
}

/** The organization's enabled LLM models and its default model (GET /v0/orgs/{org}/llm/models). */
export function useOrgLlmModels(organizationId: string): OrgLlmModels {
  const api = useMemo(() => new DocRouterOrgApi(organizationId), [organizationId])
  const [state, setState] = useState<OrgLlmModels>({ enabledModels: null, defaultModel: null })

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

/** True when the prompt's model is set and enabled (unknown while the list is not loaded). */
export function isPromptModelUsable(model: string | null | undefined, enabledModels: string[] | null): boolean {
  if (!model) return false
  return enabledModels === null || enabledModels.includes(model)
}
