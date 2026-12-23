/** @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const getAWSConfig = vi.fn()
const createAWSConfig = vi.fn()

vi.mock('@/utils/api', () => ({
  DocRouterAccountApi: class {
    getAWSConfig = getAWSConfig
    createAWSConfig = createAWSConfig
  },
  getApiErrorMsg: () => '',
}))

import AWSConfigManager from './AWSConfigManager'

const config = {
  access_key_id: '',
  secret_access_key: '',
  s3_bucket_name: 'my-bucket',
  credentials: 'instance_role',
  region: 'eu-west-1',
  bedrock_region: '',
  bedrock_scope: '',
  effective_regions: {
    region: 'eu-west-1',
    s3: 'eu-central-1',
    textract: 'eu-central-1',
    ses: 'eu-west-1',
    bedrock: 'eu-west-1',
    bedrock_scope: 'global',
    bucket_region: 'eu-central-1',
  },
}

describe('AWSConfigManager regions', () => {
  afterEach(() => {
    cleanup()
    vi.clearAllMocks()
  })

  it('shows one row per service with its region', async () => {
    getAWSConfig.mockResolvedValue(config)
    render(<AWSConfigManager />)
    await screen.findByTestId('aws-services')
    expect(screen.getByTestId('aws-service-s3').textContent).toContain('eu-central-1')
    expect(screen.getByTestId('aws-service-s3').textContent).toContain('my-bucket')
    expect(screen.getByTestId('aws-service-ses').textContent).toContain('eu-west-1')
    expect(screen.getByTestId('aws-service-bedrock').textContent).toContain('eu-west-1 (global)')
    expect(screen.getByTestId('aws-service-credentials').textContent).toContain('IAM role from the environment')
    expect(screen.getByText('Not checked yet: click Check AWS setup.')).toBeTruthy()
  })

  it('shows check problems with their fix in the service row', async () => {
    getAWSConfig.mockResolvedValue({
      ...config,
      setup_check: {
        checked_at: '2026-12-12T13:51:10',
        ok: false,
        regions: config.effective_regions,
        checks: [
          { name: 'Credentials', service: 'credentials', status: 'ok',
            detail: 'arn:aws:sts::123:assumed-role/docrouter-app-role/s (access keys)', fix: '' },
          { name: 'Bucket encryption', service: 's3', status: 'warning', detail: 'not readable', fix: '' },
          { name: 'Textract', service: 'textract', status: 'ok', detail: 'Textract answers in eu-central-1', fix: '' },
          { name: 'Bedrock', service: 'bedrock', status: 'failed',
            detail: 'not allowed to call bedrock:ListInferenceProfiles', fix: 'Add the permission.' },
        ],
      },
    })
    render(<AWSConfigManager />)
    const bedrock = await screen.findByTestId('aws-service-bedrock')
    expect(bedrock.textContent).toContain('not allowed to call bedrock:ListInferenceProfiles')
    expect(bedrock.textContent).toContain('Fix: Add the permission.')
    expect(screen.getByTestId('aws-service-s3').textContent).toContain('not readable')
    expect(screen.getByTestId('aws-service-credentials').textContent).toContain('role docrouter-app-role')
    expect(screen.getByLabelText('Problem')).toBeTruthy()
    expect(screen.getByText(/AWS setup has problems/)).toBeTruthy()
  })

  it('saves the region settings', async () => {
    getAWSConfig.mockResolvedValue(config)
    createAWSConfig.mockResolvedValue({})
    render(<AWSConfigManager />)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit configuration' }))
    expect((screen.getByLabelText('Region') as HTMLInputElement).value).toBe('eu-west-1')
    fireEvent.change(screen.getByLabelText('Bedrock region'), { target: { value: ' eu-central-1 ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(createAWSConfig).toHaveBeenCalled())
    expect(createAWSConfig.mock.calls[0][0]).not.toHaveProperty('s3_bucket_name')
    expect(createAWSConfig.mock.calls[0][0]).toMatchObject({
      region: 'eu-west-1',
      bedrock_region: 'eu-central-1',
      bedrock_scope: '',
    })
  })

  it('editing with stored keys keeps the access key ID and an empty secret', async () => {
    getAWSConfig.mockResolvedValue({
      ...config,
      credentials: 'access_keys',
      access_key_id: 'AKIATESTTESTTESTTEST',
      secret_access_key: '•'.repeat(40),
    })
    createAWSConfig.mockResolvedValue({})
    render(<AWSConfigManager />)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit configuration' }))
    expect((screen.getByLabelText('Access key ID *') as HTMLInputElement).value).toBe('AKIATESTTESTTESTTEST')
    const secret = screen.getByLabelText('Secret access key') as HTMLInputElement
    expect(secret.value).toBe('')
    expect(secret.placeholder).toBe('••••••••')
    expect(screen.getByText('Stored. Leave empty to keep it, or enter a new one.')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Region'), { target: { value: 'eu-central-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(createAWSConfig).toHaveBeenCalled())
    expect(createAWSConfig.mock.calls[0][0]).toMatchObject({
      credentials: 'access_keys',
      access_key_id: 'AKIATESTTESTTESTTEST',
      secret_access_key: '',
      region: 'eu-central-1',
    })
  })

  it('a new access key ID needs its secret before saving', async () => {
    getAWSConfig.mockResolvedValue({ ...config, credentials: 'access_keys', access_key_id: 'AKIATESTTESTTESTTEST' })
    render(<AWSConfigManager />)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit configuration' }))
    fireEvent.change(screen.getByLabelText('Access key ID *'), { target: { value: 'AKIAOTHROTHROTHROTHR' } })
    expect((screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Secret access key *'), { target: { value: 'x'.repeat(40) } })
    expect((screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('shows the permissions guide for both credentials modes, the current one first', async () => {
    getAWSConfig.mockResolvedValue({ ...config, credentials: 'access_keys', access_key_id: 'AKIATESTTESTTESTTEST' })
    render(<AWSConfigManager />)
    const guide = await screen.findByTestId('aws-permissions-guide')
    expect(guide.textContent).toContain('IAM role from the environment')
    expect(guide.textContent).toContain('Access keys of an IAM user')
    // Access-key mode: that guide is shown, with placeholders.
    const keys = screen.getByTestId('aws-guide-keys')
    expect(keys.textContent).toContain('<name>-user assumes the role <name>-role')
    expect(screen.getByTestId('aws-guide-user-policy').textContent).toContain('arn:aws:iam::ACCOUNT_ID:role/<name>-role')
    expect(screen.getByTestId('aws-guide-user-trust').textContent).toContain('arn:aws:iam::ACCOUNT_ID:user/<name>-user')
    expect(screen.getByTestId('aws-guide-keys-role-policy').textContent).toContain('arn:aws:s3:::BUCKET/*')
    expect(screen.getByTestId('aws-guide-keys-role-policy').textContent).not.toContain('my-bucket')
  })
})
