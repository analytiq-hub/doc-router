/** @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { SystemSettings } from '@docrouter/sdk'

import DefaultModelSettings from './DefaultModelSettings'

const BASE: SystemSettings = {
  textract_max_concurrent: 32,
  llm_max_concurrent_by_model: {},
  n_ocr_workers: 4,
  n_llm_workers: 4,
  n_kb_index_workers: 4,
  n_webhook_workers: 4,
  n_flow_run_workers: 4,
  default_llm_model: null,
  effective_default_llm_model: 'gpt-4o',
  default_llm_model_choices: ['gpt-4o', 'claude-sonnet-4-6'],
}

const getSystemSettings = vi.fn<() => Promise<SystemSettings>>()
const updateSystemSettings = vi.fn<(patch: unknown) => Promise<SystemSettings>>()

vi.mock('@/utils/api', () => ({
  DocRouterAccountApi: class {
    getSystemSettings = getSystemSettings
    updateSystemSettings = updateSystemSettings
  },
  getApiErrorMsg: (err: unknown) => (err instanceof Error ? err.message : 'Error'),
}))

describe('DefaultModelSettings', () => {
  beforeEach(() => {
    getSystemSettings.mockReset()
    updateSystemSettings.mockReset()
  })

  afterEach(() => cleanup())

  it('shows the automatic default with the model in use', async () => {
    getSystemSettings.mockResolvedValue({ ...BASE })
    render(<DefaultModelSettings />)
    expect(await screen.findByText('Automatic (gpt-4o)')).toBeTruthy()
    expect(screen.queryByText(/No LLM model is enabled/)).toBeNull()
  })

  it('shows the configured model', async () => {
    getSystemSettings.mockResolvedValue({ ...BASE, default_llm_model: 'claude-sonnet-4-6', effective_default_llm_model: 'claude-sonnet-4-6' })
    render(<DefaultModelSettings />)
    expect(await screen.findByText('claude-sonnet-4-6')).toBeTruthy()
  })

  it('warns when no model is enabled', async () => {
    getSystemSettings.mockResolvedValue({ ...BASE, effective_default_llm_model: null, default_llm_model_choices: [] })
    render(<DefaultModelSettings />)
    expect(await screen.findByText(/No LLM model is enabled/)).toBeTruthy()
  })

  it('saves a chosen model', async () => {
    getSystemSettings.mockResolvedValue({ ...BASE })
    updateSystemSettings.mockImplementation(async (patch) => ({ ...BASE, ...(patch as object), effective_default_llm_model: 'claude-sonnet-4-6' }))
    render(<DefaultModelSettings />)
    fireEvent.click(await screen.findByRole('combobox', { name: 'Default model' }))
    const option = await screen.findByRole('option', { name: 'claude-sonnet-4-6' })
    // Base UI selects an item on pointer up / click after the list has opened.
    fireEvent.pointerDown(option)
    fireEvent.pointerUp(option)
    fireEvent.mouseUp(option)
    fireEvent.click(option)
    await waitFor(() => expect(updateSystemSettings).toHaveBeenCalledWith({ default_llm_model: 'claude-sonnet-4-6' }))
  })
})
