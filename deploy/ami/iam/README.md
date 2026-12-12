# IAM policy for DocRouter

`docrouter-instance-policy.json` lists what DocRouter calls in AWS. Attach it to the EC2 instance's IAM
role (AWS Marketplace AMI), or to the IAM user whose access keys are entered in System > AWS. It
replaces `AmazonTextractFullAccess` in older instructions.

Before use, replace:

- `BUCKET`: the S3 bucket in System > AWS (Textract's input is staged under `textract/tmp/` and deleted
  after OCR; documents are stored in DocRouter's database).
- `ACCOUNT`: the AWS account ID (for Bedrock inference profiles).

Drop the `Bedrock` statements if no Bedrock model is used.

Optional additions:

- **KMS-encrypted bucket** (default encryption SSE-KMS with your key): `kms:GenerateDataKey` and
  `kms:Decrypt` on the key's ARN. The key policy must also allow the role or user, and the key must be in
  the bucket's region.
- **Amazon SES** (only when email is sent through SES, `SES_FROM_EMAIL`): `ses:SendEmail` and
  `ses:GetIdentityVerificationAttributes` on the verified identity.

After attaching it, System > AWS > Check AWS setup shows what works and what is missing.
