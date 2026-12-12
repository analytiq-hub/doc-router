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

  it('shows the region each service uses', async () => {
    getAWSConfig.mockResolvedValue(config)
    render(<AWSConfigManager />)
    const regions = await screen.findByTestId('aws-regions')
    expect(regions.textContent).toContain("S3 and Textract: eu-central-1 (the bucket's region)")
    expect(regions.textContent).toContain('Amazon SES: eu-west-1')
    expect(regions.textContent).toContain('Bedrock: eu-west-1, global inference profiles')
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
    expect(createAWSConfig.mock.calls[0][0]).toMatchObject({
      s3_bucket_name: 'my-bucket',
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
})
