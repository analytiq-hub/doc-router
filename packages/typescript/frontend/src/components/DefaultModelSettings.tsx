import React, { useEffect, useMemo, useState } from 'react'
import type { SystemSettings } from '@docrouter/sdk'

import { ErrorAlert } from '@/components/ErrorAlert'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { DocRouterAccountApi } from '@/utils/api'

const AUTOMATIC = '__automatic__'

/** "Default model" (System > LLM): used for new prompts without a model, and when a prompt's model is
 * not available (retired, disabled or not configured). Unset: the first enabled chat model. */
const DefaultModelSettings: React.FC = () => {
  const api = useMemo(() => new DocRouterAccountApi(), [])
  const [settings, setSettings] = useState<SystemSettings | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    api.getSystemSettings().then(setSettings).catch(setError)
  }, [api])

  const choices = settings?.default_llm_model_choices ?? []
  const effective = settings?.effective_default_llm_model ?? null
  const configured = settings?.default_llm_model ?? null
  const value = configured && choices.includes(configured) ? configured : AUTOMATIC
  const automaticLabel = effective && !configured ? `Automatic (${effective})` : 'Automatic (first enabled model)'
  const items = [
    { value: AUTOMATIC, label: automaticLabel },
    ...choices.map((model) => ({ value: model, label: model })),
  ]

  const save = async (next: string | null) => {
    if (!next || next === value) return
    setSaving(true)
    setError(null)
    try {
      setSettings(await api.updateSystemSettings({ default_llm_model: next === AUTOMATIC ? null : next }))
    } catch (e) {
      setError(e)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card data-testid="default-model-settings">
      <CardHeader className="space-y-1 pb-3">
        <CardTitle className="text-lg">Default model</CardTitle>
        <CardDescription>
          Used for new prompts created without a model, and instead of a prompt&apos;s model when that model is not
          available (retired, disabled, or its provider not configured).
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <ErrorAlert error={error} />
        {settings && !effective ? (
          <p className="text-sm text-destructive">No LLM model is enabled. Enable a provider and a model below.</p>
        ) : null}
        <Select value={value} items={items} onValueChange={(next) => void save(next as string | null)} disabled={!settings || saving}>
          <SelectTrigger aria-label="Default model" className="w-full max-w-md">
            <SelectValue />
          </SelectTrigger>
          <SelectContent className="max-h-72">
            {items.map((item) => (
              <SelectItem key={item.value} value={item.value}>
                {item.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">
          Only enabled chat models that support structured output and read PDFs are listed (text-only models cannot be the default).
        </p>
      </CardContent>
    </Card>
  )
}

export default DefaultModelSettings
