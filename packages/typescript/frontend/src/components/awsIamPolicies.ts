/**
 * IAM policies for the AWS setup guide (System > AWS), with placeholders: BUCKET, ACCOUNT_ID, <name>.
 *
 * ROLE_POLICY is deploy/ami/iam/docrouter-instance-policy.json (generated from
 * packages/python/analytiq_data/aws/iam_policy.py); awsIamPolicies.spec.ts checks they match.
 */

export type PolicyDocument = Record<string, unknown>

const VERSION = '2012-10-17'

/** The permissions DocRouter needs, on the role it runs as. */
export const ROLE_POLICY: PolicyDocument = {
  Version: VERSION,
  Statement: [
    {
      Sid: 'Textract',
      Effect: 'Allow',
      Action: [
        'textract:StartDocumentTextDetection',
        'textract:GetDocumentTextDetection',
        'textract:StartDocumentAnalysis',
        'textract:GetDocumentAnalysis',
      ],
      Resource: '*',
    },
    {
      Sid: 'BucketObjects',
      Effect: 'Allow',
      Action: [
        's3:GetObject',
        's3:PutObject',
        's3:DeleteObject',
        's3:AbortMultipartUpload',
        's3:ListMultipartUploadParts',
      ],
      Resource: 'arn:aws:s3:::BUCKET/*',
    },
    {
      Sid: 'Bucket',
      Effect: 'Allow',
      Action: ['s3:ListBucket', 's3:GetEncryptionConfiguration', 's3:ListBucketMultipartUploads'],
      Resource: 'arn:aws:s3:::BUCKET',
    },
    {
      Sid: 'Bedrock',
      Effect: 'Allow',
      Action: ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'],
      Resource: [
        'arn:aws:bedrock:*::foundation-model/*',
        'arn:aws:bedrock:*:*:inference-profile/*',
        'arn:aws:bedrock:*:*:application-inference-profile/*',
      ],
    },
    {
      Sid: 'BedrockDiscovery',
      Effect: 'Allow',
      Action: ['bedrock:ListInferenceProfiles', 'bedrock:GetFoundationModelAvailability'],
      Resource: '*',
    },
    {
      Sid: 'BedrockModelSubscriptions',
      Effect: 'Allow',
      Action: ['aws-marketplace:ViewSubscriptions', 'aws-marketplace:Subscribe', 'aws-marketplace:Unsubscribe'],
      Resource: '*',
    },
  ],
}

/** Add to ROLE_POLICY when email is sent through Amazon SES. */
export const SES_STATEMENT: PolicyDocument = {
  Sid: 'SES',
  Effect: 'Allow',
  Action: ['ses:SendEmail', 'ses:GetIdentityVerificationAttributes'],
  Resource: '*',
}

/** Add to ROLE_POLICY when the bucket is encrypted with a KMS key. */
export const KMS_STATEMENT: PolicyDocument = {
  Sid: 'BucketKmsKey',
  Effect: 'Allow',
  Action: ['kms:GenerateDataKey', 'kms:Decrypt'],
  Resource: 'arn:aws:kms:REGION:ACCOUNT_ID:key/KEY_ID',
}

/** Trust policy of a role used as an EC2 instance profile. */
export const EC2_TRUST_POLICY: PolicyDocument = {
  Version: VERSION,
  Statement: [{ Effect: 'Allow', Principal: { Service: 'ec2.amazonaws.com' }, Action: 'sts:AssumeRole' }],
}

/** Trust policy of a role used through EKS Pod Identity. */
export const EKS_TRUST_POLICY: PolicyDocument = {
  Version: VERSION,
  Statement: [
    {
      Effect: 'Allow',
      Principal: { Service: 'pods.eks.amazonaws.com' },
      Action: ['sts:AssumeRole', 'sts:TagSession'],
    },
  ],
}

/** The access-key user's only permission: assume the role. */
export const USER_POLICY: PolicyDocument = {
  Version: VERSION,
  Statement: [{ Effect: 'Allow', Action: 'sts:AssumeRole', Resource: 'arn:aws:iam::ACCOUNT_ID:role/<name>-role' }],
}

/** Trust policy of the role the access-key user assumes. */
export const USER_TRUST_POLICY: PolicyDocument = {
  Version: VERSION,
  Statement: [
    { Effect: 'Allow', Principal: { AWS: 'arn:aws:iam::ACCOUNT_ID:user/<name>-user' }, Action: 'sts:AssumeRole' },
  ],
}
