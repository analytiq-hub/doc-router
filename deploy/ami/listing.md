---
# The product: deploy/ami/aws_marketplace.py reads these settings ({version} is the release, vX.Y.Z).
product: DocRouter Community Edition
product-id: prod-y5v5joehhccfs
artifacts-folder: docrouter-ce
template: deploy/ami/cloudformation/docrouter.yaml
diagram: deploy/ami/cloudformation/diagram/architecture.png
ami-name: docrouter-ce-{version}-*
instance-type: m6i.xlarge
build: make ami VERSION={version}
---

# DocRouter Community Edition: AWS Marketplace listing

The text of the version form, as it is now: `make aws-marketplace-submit VERSION=vX.Y.Z` sends it with every
new version, with that version's section of [release-notes.md](release-notes.md). Edit it here when the
product changes; `make aws-marketplace-diff VERSION=vX.Y.Z` shows what changes against the live version. Git
history and the product's versions on Marketplace keep the earlier text. Each field is a `text` block (one
line per paragraph or list item); `tests/test_listing_text.py` checks the Seller Guide's limits.

Derived, not written here: the version title (the tag), the AMI (the seller account's AMI named for the
version), the template and diagram links (the tag's files, uploaded to the version's folder of the listing
artifacts bucket). Fixed in `aws_marketplace.py`: the IAM access role
(`arn:aws:iam::532494506947:role/DocRouterMarketplaceAmiIngestion`), Ubuntu 24.04 LTS, user `ubuntu`,
scanning port 22, the standalone AMI's security group (443 and 80 for users, 22 for administrators), the AMI
parameter name `ImageId`.

Two delivery options: the standalone AMI and the AMI with CloudFormation.

## Delivery option 1: AMI (standalone)

**Usage instructions** (4,000):

<!-- field: ami-usage -->
```text
1. Launch the instance with a security group allowing ports 443 and 80 from your users and 22 from your administrators. m6i.xlarge is recommended (at least 16 GB of memory).
2. Open https://<public DNS name of the instance>/ and accept the self-signed certificate warning (you can install your own certificate later).
3. Sign in as admin with the instance ID (i-...) as the password, then set a new password.
4. For OCR (Amazon Textract), LLM extraction (Amazon Bedrock) and email (Amazon SES): open System > AWS, expand "How to give DocRouter AWS permissions", and follow the guide for "IAM role from the environment": create an S3 bucket and an IAM role with the policy shown there, and attach the role to the instance.
5. In System > AWS, choose Edit configuration, enter the bucket name, choose "IAM role from the environment" and save. Check AWS setup shows what works and what is missing.
6. To use Bedrock models, enable the AWS Bedrock provider in System > LLM.

Administration over SSH (user ubuntu): back up with sudo docrouter-backup and copy the file off the instance; upgrade with sudo docrouter-upgrade vX.Y.Z; after enlarging the volume in the EC2 console, run sudo docrouter-disk-grow. Settings: /etc/docrouter/override.env.
```
<!-- end -->

## Delivery option 2: AMI with CloudFormation

**Delivery option title** (72):

<!-- field: cfn-title -->
```text
DocRouter with VPC, S3 bucket and IAM role (CloudFormation)
```
<!-- end -->

**Short description** (1,000; buyers see the first 188 characters without "show more", the limit kept here):

<!-- field: cfn-short -->
```text
Deploys DocRouter on an EC2 instance with its S3 bucket, a least-privilege IAM role and network access, ready for Amazon Textract and Bedrock. Optionally encrypted with your KMS key.
```
<!-- end -->

**Long description** (3,000):

<!-- field: cfn-long -->
```text
The CloudFormation stack creates everything DocRouter needs in your account, in the Region you choose:

- A VPC with a public subnet, or the VPC and subnet you give.
- An Amazon S3 bucket for Textract's input (encrypted, public access blocked, staged files deleted after a day).
- An IAM role for the instance with only the permissions DocRouter uses: Amazon Textract, the bucket, Amazon Bedrock, and Amazon SES and your KMS key when you choose them. No access keys are stored.
- A security group: HTTPS for your users and SSH for your administrators, each from the network you give.
- The DocRouter instance with an encrypted disk that holds the database and documents, and termination protection.

DocRouter starts with the bucket and the role already configured: sign in, run Check AWS setup, and start processing documents. Upgrades are done on the instance (docrouter-upgrade), so updating the stack never replaces it.
```
<!-- end -->

**Usage instructions** (4,000):

<!-- field: cfn-usage -->
```text
1. Choose this delivery option and launch the CloudFormation template. In "Configure stack options", turn on termination protection.
2. Parameters: set "Who may open DocRouter" (HTTPS) to your users' network (for example 203.0.113.0/24, or 0.0.0.0/0 for all IP addresses). Set "Who may connect with SSH" to your administrators' network (required; SSH is needed for backups and upgrades). An EC2 key pair is optional. Optionally change the instance type (m6i.xlarge recommended) or the disk size (100 GiB by default; it can be grown later). Leave the VPC and subnet empty to create a new VPC. Optional: Bedrock inference profiles (global, or geo for data residency), an Amazon SES sender address verified in this Region, a KMS key ARN to encrypt the bucket and the disk (its key policy must allow the instance role and Amazon EC2).
3. Acknowledge that the stack creates IAM resources and create it. It takes about 10 minutes.
4. Open the SiteUrl output and accept the self-signed certificate warning. Sign in as admin with the password shown in the FirstSignIn output (the instance ID), then set a new password.
5. In System > AWS, click Check AWS setup: the bucket, Textract and Bedrock should all be ready. To use Bedrock models, enable the AWS Bedrock provider in System > LLM and grant model access in the Bedrock console for this Region. If Check AWS setup says a model's AWS Marketplace subscription is not active, run the model once in the Bedrock console (Playground).

Administration over SSH (user ubuntu): back up with sudo docrouter-backup and copy the file off the instance; upgrade with sudo docrouter-upgrade vX.Y.Z (not by updating the stack); to grow the disk, use Modify volume in the EC2 console, then sudo docrouter-disk-grow. Keep the existing values for the AMI and the disk size when updating the stack: changing them replaces the instance.

Uninstall: back up first. Turn off termination protection on the stack and on the instance (EC2 > Actions > Instance settings > Change termination protection), empty the S3 bucket, then delete the stack. Deleting the stack deletes the instance and its disk.
```
<!-- end -->

## Regions

Add to the product (Marketplace copies the AMI): us-east-1, us-east-2, us-west-1, us-west-2, ca-central-1,
eu-west-1, eu-west-2, eu-west-3, eu-central-1, ap-northeast-2, ap-southeast-1, ap-southeast-2. Future Region
support off.

Not yet: eu-south-2 (an opt-in Region, not enabled in the test account, so the template has not been launched
there; no Amazon SES). Add it in a later version after enabling it in the test account and running
`make tests-aws-cfn AMI=... REGION=eu-south-2`.

Checked for every listed Region (2026-12-13): Amazon Textract is offered; all five instance types of the
template (t3.xlarge, m6i.xlarge, m6i.2xlarge, m7i.xlarge, m7i.2xlarge) are offered in the first Availability
Zone, which the template's new VPC uses. Launched and tested: us-east-1 and eu-west-1 (with a KMS key).
