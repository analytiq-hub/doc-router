# DocRouter Community Edition: AWS Marketplace release notes

One section per version submitted, newest first: `make aws-marketplace-submit VERSION=vX.Y.Z` sends the text
under `## vX.Y.Z` as is (30,000 characters at most). Write the section before submitting. Versions before
v55.0.7 were entered in the portal.

## v55.0.9

- CloudFormation: "Who may connect with SSH" is required again: enter your administrators' network (for example 203.0.113.0/24). Like "Who may open DocRouter", it has no default.

## v55.0.8

- CloudFormation: SSH is optional. Leave "Who may connect with SSH" empty and the stack opens no SSH port; add it later by updating the stack.
- After a restore, the admin password is the instance's ID until it is changed, as after the first start.
- System > LLM: model costs are shown in $ per 1M tokens.

## v55.0.7

- New delivery option: AMI with CloudFormation. The stack creates a VPC (or uses yours), an S3 bucket, an IAM role with least-privilege permissions, a security group and the instance, encrypted with AWS-managed keys or your KMS key.
- AWS Regions: S3 and Textract run in the bucket's Region; Amazon SES and Bedrock in the Region set in System > AWS (default: the instance's Region). Bedrock global or geography inference profiles.
- System > AWS: Check AWS setup tests credentials, the bucket, Textract, SES and Bedrock, and says how to fix what fails; step-by-step guides for the IAM role and for access keys.
- Default LLM model, used when a prompt's model is no longer enabled.
- docrouter-disk-grow: grow the disk online after enlarging the volume.
- Fixes: the site could answer 502 after the first start until nginx was restarted; models disabled in System > LLM no longer come back after a restart.
