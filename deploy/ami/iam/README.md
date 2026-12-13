# IAM policy for DocRouter

`docrouter-instance-policy.json` lists what DocRouter calls in AWS. Attach it to the EC2 instance's IAM
role (AWS Marketplace AMI), or to the IAM user whose access keys are entered in System > AWS. It
replaces `AmazonTextractFullAccess` in older instructions.

Before use, replace:

- `BUCKET`: the S3 bucket in System > AWS, used by DocRouter only. Object access covers the whole bucket:
  Textract's input is staged under `textract/tmp/` and deleted after OCR, and the bucket will also hold
  documents (blob store). The multipart actions are for large uploads.
- `ACCOUNT`: the AWS account ID (for Bedrock inference profiles).

Drop the `Bedrock*` statements if no Bedrock model is used. `BedrockModelSubscriptions` holds the AWS
Marketplace subscription permissions for models sold through AWS Marketplace (e.g. Claude). If Check AWS
setup reports a model's subscription as not active, run the model once in the Bedrock console (Playground)
with the same AWS account. `BedrockDiscovery` is only used by Check AWS setup.

With an IAM user's access keys (installs outside EC2), attach this policy to the app role
(`<name>-role`) and give the user only `sts:AssumeRole` on that role: DocRouter assumes the role for all
AWS calls, Bedrock included.

Optional additions:

- **KMS-encrypted bucket** (default encryption SSE-KMS with your key): `kms:GenerateDataKey` and
  `kms:Decrypt` on the key's ARN. The key policy must also allow the role or user, and the key must be in
  the bucket's region.
- **Amazon SES** (only when email is sent through SES, `SES_FROM_EMAIL`): `ses:SendEmail` and
  `ses:GetIdentityVerificationAttributes` on the verified identity.

After attaching it, System > AWS > Check AWS setup shows what works and what is missing.
