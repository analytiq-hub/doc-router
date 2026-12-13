import React, { useState } from 'react'
import { KeyRound, Server } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

import {
  EC2_TRUST_POLICY,
  EKS_TRUST_POLICY,
  KMS_STATEMENT,
  ROLE_POLICY,
  SES_STATEMENT,
  USER_POLICY,
  USER_TRUST_POLICY,
  type PolicyDocument,
} from './awsIamPolicies'

/** A JSON policy with a Copy button. */
const PolicyBlock: React.FC<{ title: string; policy: PolicyDocument; testId: string }> = ({ title, policy, testId }) => {
  const text = JSON.stringify(policy, null, 2)
  const [copied, setCopied] = useState(false)
  return (
    <div className="space-y-1" data-testid={testId}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-foreground">{title}</span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            void navigator.clipboard?.writeText(text).then(() => {
              setCopied(true)
              setTimeout(() => setCopied(false), 1500)
            })
          }}
        >
          {copied ? 'Copied' : 'Copy'}
        </Button>
      </div>
      <pre className="max-h-72 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs text-foreground">{text}</pre>
    </div>
  )
}

const Step: React.FC<{ n: number; children: React.ReactNode }> = ({ n, children }) => (
  <li className="flex gap-3">
    <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-medium text-foreground">
      {n}
    </span>
    <div className="min-w-0 flex-1 space-y-2">{children}</div>
  </li>
)

const Placeholders: React.FC = () => (
  <p>
    Replace <code>BUCKET</code> (the S3 bucket in the configuration), <code>ACCOUNT_ID</code> (the AWS account) and{' '}
    <code>&lt;name&gt;</code> (a name you choose, e.g. <code>docrouter-app</code>).
  </p>
)

const Optional: React.FC = () => (
  <div className="space-y-2">
    <p>Add to the permissions policy when needed:</p>
    <PolicyBlock title="Email through Amazon SES" policy={SES_STATEMENT} testId="aws-guide-ses" />
    <PolicyBlock
      title="Bucket encrypted with a KMS key (the key policy must allow the role too)"
      policy={KMS_STATEMENT}
      testId="aws-guide-kms"
    />
  </div>
)

/** How to give DocRouter AWS permissions: the same in every state, one guide per credentials mode. */
const AwsPermissionsGuide: React.FC<{ mode: 'instance_role' | 'access_keys' }> = ({ mode }) => (
  <details className="text-sm text-muted-foreground" data-testid="aws-permissions-guide">
    <summary className="cursor-pointer select-none text-foreground">How to give DocRouter AWS permissions</summary>
    {/* key: the settings load after the first render; open the tab of the current mode once known. */}
    <Tabs key={mode} defaultValue={mode} className="mt-3">
      <TabsList variant="line" className="h-auto w-full justify-start gap-4 border-b p-0">
        <TabsTrigger value="instance_role" className="h-auto px-1 pb-2 pt-0 text-sm">
          <Server aria-hidden />
          IAM role from the environment
        </TabsTrigger>
        <TabsTrigger value="access_keys" className="h-auto px-1 pb-2 pt-0 text-sm">
          <KeyRound aria-hidden />
          Access keys of an IAM user
        </TabsTrigger>
      </TabsList>

      <TabsContent value="instance_role" className="mt-3 space-y-3" data-testid="aws-guide-role">
        <p>For DocRouter on EC2 (including the AWS Marketplace AMI) or on Kubernetes (EKS). No keys are stored.</p>
        <Placeholders />
        <ol className="space-y-4">
          <Step n={1}>
            <p>
              Create an IAM role <code>&lt;name&gt;-role</code> with the trust policy for where DocRouter runs. With
              IRSA, use the trust policy for your cluster&apos;s OIDC provider instead.
            </p>
            <PolicyBlock title="Trust policy: EC2" policy={EC2_TRUST_POLICY} testId="aws-guide-ec2-trust" />
            <PolicyBlock title="Trust policy: EKS Pod Identity" policy={EKS_TRUST_POLICY} testId="aws-guide-eks-trust" />
          </Step>
          <Step n={2}>
            <p>Add this permissions policy to the role.</p>
            <PolicyBlock title="Permissions policy" policy={ROLE_POLICY} testId="aws-guide-role-policy" />
            <Optional />
          </Step>
          <Step n={3}>
            <p>
              Give the role to DocRouter. EC2: Actions → Security → Modify IAM role. EKS: associate the role with
              DocRouter&apos;s service account (Pod Identity association, or the IRSA annotation).
            </p>
          </Step>
          <Step n={4}>
            <p>
              In <b>Edit configuration</b>, choose <b>IAM role from the environment</b> and save; then click{' '}
              <b>Check AWS setup</b>.
            </p>
          </Step>
        </ol>
      </TabsContent>

      <TabsContent value="access_keys" className="mt-3 space-y-3" data-testid="aws-guide-keys">
        <p>
          For DocRouter outside AWS. The rule: the user <code>&lt;name&gt;-user</code> assumes the role{' '}
          <code>&lt;name&gt;-role</code> (e.g. <code>docrouter-app-user</code> assumes <code>docrouter-app-role</code>);
          DocRouter makes every AWS call as the role.
        </p>
        <Placeholders />
        <ol className="space-y-4">
          <Step n={1}>
            <p>
              Create the IAM user <code>&lt;name&gt;-user</code> with only this policy.
            </p>
            <PolicyBlock title="User policy" policy={USER_POLICY} testId="aws-guide-user-policy" />
          </Step>
          <Step n={2}>
            <p>
              Create an access key for the user: IAM → Users → <code>&lt;name&gt;-user</code> → Security credentials →
              Create access key.
            </p>
          </Step>
          <Step n={3}>
            <p>
              Create the IAM role <code>&lt;name&gt;-role</code> with this trust policy, so the user may assume it.
            </p>
            <PolicyBlock title="Trust policy" policy={USER_TRUST_POLICY} testId="aws-guide-user-trust" />
          </Step>
          <Step n={4}>
            <p>Add this permissions policy to the role.</p>
            <PolicyBlock title="Permissions policy" policy={ROLE_POLICY} testId="aws-guide-keys-role-policy" />
            <Optional />
          </Step>
          <Step n={5}>
            <p>
              In <b>Edit configuration</b>, choose <b>Access keys of an IAM user</b>, enter the key and save; then click{' '}
              <b>Check AWS setup</b>.
            </p>
          </Step>
        </ol>
      </TabsContent>
    </Tabs>
  </details>
)

export default AwsPermissionsGuide
