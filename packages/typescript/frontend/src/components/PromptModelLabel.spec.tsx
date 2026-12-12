/** @vitest-environment jsdom */
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import PromptModelLabel from './PromptModelLabel'

describe('PromptModelLabel', () => {
  afterEach(() => cleanup())

  it('shows an enabled model without a badge', () => {
    render(<PromptModelLabel model="gpt-4o" enabledModels={['gpt-4o']} defaultModel="gpt-4o" />)
    expect(screen.getByText('gpt-4o')).toBeTruthy()
    expect(screen.queryByTestId('prompt-model-default-badge')).toBeNull()
  })

  it('shows the default model badge when the model is not enabled', () => {
    render(<PromptModelLabel model="gpt-4o-mini" enabledModels={['claude-sonnet-4-6']} defaultModel="claude-sonnet-4-6" />)
    const badge = screen.getByTestId('prompt-model-default-badge')
    expect(badge.getAttribute('title')).toContain('gpt-4o-mini is not enabled')
    expect(screen.getByText('gpt-4o-mini')).toBeTruthy()
    expect(screen.getByText('Default: claude-sonnet-4-6')).toBeTruthy()
  })

  it('compact: shows only the badge, with the prompt model in the tooltip', () => {
    render(<PromptModelLabel compact model="gpt-4o-mini" enabledModels={['claude-sonnet-4-6']} defaultModel="claude-sonnet-4-6" />)
    expect(screen.queryByText('gpt-4o-mini')).toBeNull()
    expect(screen.getByTestId('prompt-model-default-badge').getAttribute('title')).toContain('gpt-4o-mini')
    expect(screen.getByText('Default: claude-sonnet-4-6')).toBeTruthy()
  })

  it('shows the default model badge when the prompt has no model', () => {
    render(<PromptModelLabel model={undefined} enabledModels={['gpt-4o']} defaultModel="gpt-4o" />)
    expect(screen.getByText('Default: gpt-4o')).toBeTruthy()
  })

  it('an old Bedrock name with a region prefix counts as its catalog name', () => {
    render(
      <PromptModelLabel
        model="us.anthropic.claude-sonnet-4-6"
        enabledModels={['anthropic.claude-sonnet-4-6']}
        defaultModel="anthropic.claude-sonnet-4-6"
      />,
    )
    expect(screen.queryByTestId('prompt-model-default-badge')).toBeNull()
    expect(screen.getByText('anthropic.claude-sonnet-4-6')).toBeTruthy()
  })

  it('shows no badge while the model list is not loaded', () => {
    render(<PromptModelLabel model="gpt-4o-mini" enabledModels={null} defaultModel={null} />)
    expect(screen.queryByTestId('prompt-model-default-badge')).toBeNull()
  })

  it('says when no model is enabled at all', () => {
    render(<PromptModelLabel model="gpt-4o-mini" enabledModels={[]} defaultModel={null} />)
    expect(screen.getByText('No model enabled')).toBeTruthy()
  })
})
