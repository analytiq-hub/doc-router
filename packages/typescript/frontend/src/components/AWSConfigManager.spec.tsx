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
})
