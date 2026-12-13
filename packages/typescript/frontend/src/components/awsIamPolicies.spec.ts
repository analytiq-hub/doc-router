import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

import { ROLE_POLICY } from './awsIamPolicies'

describe('AWS IAM policies of the setup guide', () => {
  it('the permissions policy is deploy/ami/iam/docrouter-instance-policy.json', () => {
    const file = resolve(__dirname, '../../../../../deploy/ami/iam/docrouter-instance-policy.json')
    expect(ROLE_POLICY).toEqual(JSON.parse(readFileSync(file, 'utf8')))
  })
})
