# IAM policy for DocRouter

`docrouter-instance-policy.json` lists what DocRouter calls in AWS. Put it on the IAM role DocRouter runs
as:

- **IAM role from the environment**: the EC2 instance's role (AWS Marketplace AMI), or the role bound to
  DocRouter's Kubernetes service account (EKS Pod Identity or IRSA).
- **Access keys of an IAM user**: the role the user assumes (`<name>-user` assumes `<name>-role`). The user
  needs only `sts:AssumeRole` on the role, and the role must trust the user.

**System > AWS > How to give DocRouter AWS permissions** has step-by-step guides for both cases, with
these policies (placeholders `BUCKET`, `ACCOUNT_ID`, `<name>`), the user policy and the trust policies.
Check AWS setup then shows what works and what is missing.

Replace `BUCKET` with the S3 bucket in System > AWS (used by DocRouter only; object
access covers the whole bucket: Textract's input is staged under `textract/tmp/`, and the bucket will also
hold documents). Drop the `Bedrock*` statements if no Bedrock model is used. Add, when needed:

- KMS-encrypted bucket: `kms:GenerateDataKey` and `kms:Decrypt` on the key's ARN (the key policy must allow
  the role too; the key must be in the bucket's region).
- Email through Amazon SES (`SES_FROM_EMAIL`): `ses:SendEmail` and `ses:GetIdentityVerificationAttributes`.

The file is generated from `packages/python/analytiq_data/aws/iam_policy.py`
(`python -c "import analytiq_data as ad; ad.aws.write_policy_file()"`); tests check that it is up to date and
that the guide in System > AWS (`frontend/src/components/awsIamPolicies.ts`) shows the same policy.
