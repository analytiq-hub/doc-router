# AWS region support: S3, Textract, Bedrock, KMS, default model

Status (2026-12-12): **phase 0 done** (merged to `main`); **phase 1 done** (branch `aws-regions`, checked on
real AWS); **phase 2 done** except a live Converse call per model (`make tests-aws-live`, phase 3); phases 3–4
not started. Upgrade note: no migration; with the setting unset, existing installs use the first enabled
chat model as default (catalog order, Anthropic first) instead of the old implicit `gpt-4o-mini`: set the
default in System > LLM after upgrading. Until phase 4 the AWS Marketplace listing is restricted to
`us-east-1` (see `docs/aws_marketplace_ami_plan.md`).

## Problem

- Every AWS call uses `us-east-1` (`get_aws_client_async(region_name="us-east-1")`, and the region
  hard-coded in `analytiq_data/llm/llm_aws.py`, `analytiq_data/aws/textract.py`, `app/email_utils.py`).
- Textract's asynchronous API reads the document from S3, and **the bucket must be in the Textract
  region**. A buyer in `eu-west-1` with a bucket there gets failed OCR.
- Bedrock model IDs in `analytiq_data/llm/providers.py` are `us.` inference profiles, callable only from
  US regions.
- `gpt-4o-mini` is hard-coded as DocRouter's default model in seven places; OpenAI is retiring it, and
  Bedrock-only installs (AMI) have no OpenAI key at all.
- Setup errors (wrong keys, wrong bucket region, missing permissions, model not enabled) surface only as
  failed OCR or LLM runs in the worker log.
- Customers may require their own KMS key on the bucket and the disk.

## Goals

- DocRouter works in every listed region. Textract runs in the bucket's region; Bedrock uses `global.`
  profiles by default, or geography-only profiles for customers that need data residency.
- Bedrock language models through one API: **Converse** (LiteLLM `bedrock/converse/...`).
- One configurable default model; prompts whose model is unusable fall back to it silently.
- Customer-managed KMS keys optional, with no DocRouter configuration in the common case.
- Clear setup errors on demand and on save, not later in the worker log.
- Unchanged behaviour until configured: no region settings means `us-east-1` and today's model IDs.

## Decisions (2026-12-12)

- Listing regions (phase 4): the 4 US regions, ca-central-1, eu-west-1, eu-west-2, eu-west-3,
  eu-central-1, eu-south-2; optionally ap-northeast-2, ap-southeast-1, ap-southeast-2. **No Tokyo** for
  now. Future region support off.
- Bedrock scope defaults to `global`; configurable to `geo`.
- KMS is optional; the default is SSE-S3 (bucket) and default EBS encryption (disk).
- Default-model fallback is **silent**: no UI indication, prompts never rewritten, result schema
  unchanged; each fallback is logged.
- The setup check is **not periodic**: button, on save, at startup.
- SSH stays on in the CloudFormation delivery (admins need it for backups, restore, upgrades and
  `override.env`); only its source CIDR is configurable.
- The standalone AMI delivery option stays alongside CloudFormation (phase 4).
- Data stays on the root disk; `docrouter-disk-grow` grows it after Modify volume.
- Bedrock model catalog is curated (not every Bedrock model); several versions of a line can coexist and
  leave the catalog only when the vendor retires them.

## Facts this plan relies on

- **Textract regions** (botocore 1.43 endpoint data): us-east-1, us-east-2, us-west-1, us-west-2,
  ca-central-1, eu-west-1, eu-west-2, eu-west-3, eu-central-1, eu-south-2, ap-northeast-2, ap-south-1,
  ap-southeast-1, ap-southeast-2. The SDK list is a hint, not a limit: botocore builds
  `textract.<region>.amazonaws.com` for any region, and AWS decides whether it exists (Tokyo's endpoint
  resolves although the list omits it). Source of truth: the AWS region catalog
  (`/aws/service/global-infrastructure/services/<service>/regions`) or a probe call.
- **Bedrock**: newer models are callable only through inference profiles, `us.` / `eu.` / `apac.`
  (callable from that geography, served there) or `global.` (served anywhere). Others use a base ID in the
  regions that host them. Access is per account and region.
- **Structured output through Converse** (AWS model cards, 2026-12-12): GPT-6.3 Astra, GPT-6.2 Sol,
  GPT-6.1 Terra, GPT-6 Luna and gpt-oss-20b support JSON Schema output; gpt-oss-120b is on AWS's
  structured-output page but not on its model card (verify). GPT-6.x: profiles only (`us.`, `global.`);
  GPT-OSS: base ID only, in 17 regions.

## Design

### 0. Default model and silent fallback (all providers)

- **Setting**: "Default model" in System > LLM (system admin), chosen from enabled chat models. If unset:
  the first enabled chat model that can be a default (text-only models only if nothing else is enabled).
  If none: runs fail with "No LLM model is enabled". A model without structured output or without PDF
  input (text only) cannot be chosen (`ad.llm.can_be_default`).
- **One helper** `ad.llm.default_model()` replaces the seven hard-coded `gpt-4o-mini`: fallbacks in
  `llm/models.py`, `llm/llm.py` (x2), `docrouter_flows/services.py` (x2); default for new prompts in
  `app/routes/prompts.py` and the Python SDK; the chat agent's `agent/tools/prompt_tools.py`.
- **Fallback**, decided by `ad.llm.resolve_model(prompt_model)`:
  - a. the prompt's model is **not enabled** (not in the enabled list of an enabled, configured provider:
    removed from the catalog, disabled, no key, unknown name): use the default;
  - b. the vendor answers with a **"model gone" error** (model not found, invalid model identifier,
    deprecated / end of life): retry once on the default. Every run tries the prompt's model first. Never on
    other errors (credentials, quota, throttling, content).
- Each fallback writes one log line (prompt model, reason, default used). Nothing else is stored.
- "Model gone" errors are recognized by a pure function `is_model_gone_error(exc)` (vendor messages matched
  by pattern, as LiteLLM wraps vendor errors in its own types).

### 1. Regions

Two settings with the AWS configuration (`cloud_config`, type `aws`), editable in System > AWS:

| Setting | Default | Used for |
|---|---|---|
| `region` | AMI: the instance's region (`firstboot.sh` writes `AWS_REGION` from instance metadata unless `override.env` sets it); elsewhere `us-east-1` | SES; default for `bedrock_region` |
| `bedrock_region` | `region` | Bedrock calls |

- **Textract runs in the bucket's region**, from `HeadBucket` (the `x-amz-bucket-region` header, also sent
  with a 403 or 301; cached). No `s3:GetBucketLocation` permission needed.
  No Textract setting; bucket and Textract can never mismatch. If Textract does not exist there, the
  setup check says so.
- `bedrock_scope`: `global` (default) or `geo` (see section 2).
- A pure function `resolve_regions(config, bucket_region)` returns the region per service. AWS clients
  are cached per (env, region) with the existing 30 s re-check of the stored configuration.
- **Done** (`analytiq_data/aws/regions.py`): `get_aws_client_for(client, service)` for Textract/S3, SES and
  Bedrock; the bucket's region is cached (a failed lookup falls back to `region`, retried after 60 s);
  System > AWS edits the three settings and shows the region per service; firstboot writes `AWS_REGION`
  from instance metadata (`placement/region`) unless `override.env` sets it.
- **Deployment defaults** (environment, used when the System > AWS field is empty): `AWS_REGION`,
  `AWS_BEDROCK_REGION`, `AWS_BEDROCK_SCOPE`. Set by Helm (`config.region`, `config.bedrockRegion`,
  `config.bedrockScope`), the AMI's `override.env`, and later the CloudFormation template.
- **Upgrade note (Helm)**: `config.region` was passed as `AWS_REGION` but ignored; SES and Bedrock now use
  it. An install with `config.region` set to a region other than `us-east-1` moves SES and Bedrock there
  (the SES sender must be verified and Bedrock model access granted in that region). To keep
  `us-east-1`: set Region to `us-east-1` in System > AWS, or `config.region: ""`.

### 2. Bedrock: computed model IDs, Converse

- **Catalog marks**: each Bedrock model in `providers.py` is marked `profile` (Claude, GPT-6.x, Nova) or
  `base` (GPT-OSS, Mistral, Titan, Cohere embeddings). Catalog names have no region prefix
  (`anthropic.claude-sonnet-4-6`).
- **ID to call** is a pure function `bedrock_invoke_id(model, region, scope)`:
  - `profile` + `global` -> `global.<model>`;
  - `profile` + `geo` -> `us.` / `eu.` / `apac.` by the region's geography;
  - `base` -> `<model>` (in the region).
- **Old names keep working**: a stored name with a `us.` / `eu.` / `apac.` / `global.` prefix is stripped
  to the catalog name before resolving. No database migration.
- **Calls**: LiteLLM Converse route (`bedrock/converse/<id>`) with `bedrock_region` and the default
  credential chain (instance role). Embeddings stay on InvokeModel with the same ID resolution.
- **Capabilities** (structured output, PDF input, limits, prices) from LiteLLM's model data. Models
  without structured output are not offered for prompts with a schema.
- **Availability** is checked by the setup check (section 3), not by a background job; runs that hit an
  unavailable model fall back (section 0).
- **Test dialog** on the provider pages stays as it is (one message, streamed, no schema); its endpoint
  (`POST /v0/account/llm/run`) goes through the same ID resolution, so it calls the same ID as real runs.
  Structured output is checked by `make tests-aws-live`, not in the UI.
- **Models to add** (available; enabled by default only after a schema extraction test):
  - OpenAI GPT-OSS: `openai.gpt-oss-120b-1:0`, `openai.gpt-oss-20b-1:0` (`base`);
  - OpenAI GPT-6.x, the newest of each line: `openai.gpt-6.3-astra`, `openai.gpt-6.2-sol`,
    `openai.gpt-6.1-terra`, `openai.gpt-6-luna` (`profile`). No GPT-5.x;
  - Mistral: `mistral.mistral-large-3-675b-instruct`, `mistral.magistral-small-2509`,
    `mistral.ministral-3-14b-instruct`, `mistral.pixtral-large-2502-v1:0` (`base`). Not the older Mistral
    models without structured output.

- **Done** (`analytiq_data/llm/bedrock.py`): marks `profile` / `geo` (geography profiles only: Pixtral) /
  `base`; `bedrock_invoke_id`, `canonical_model` (old prefixed names, also in the provider sync, the default
  model setting and the prompt editor); `add_aws_params` sets `bedrock/converse/<id>` (chat) or
  `bedrock/<id>` (embeddings) for every Bedrock call, including the Test dialog; catalog names LiteLLM knows
  only with a prefix (GPT-6.3-astra, GPT-6.1-terra) are registered under the catalog name; Bedrock lines in
  the setup check. LiteLLM has no structured-output data for GPT-6.x: prompts with a schema run on them
  without the schema (as for any model without structured output) until `make tests-aws-live` settles it.
  Not done: hiding models without structured output from prompts that have a schema.

### 3. Setup check ("Check AWS setup")

Run by a **button** in System > AWS, on save, and at startup when AWS is configured (logged). Not
periodic. The page shows one line per check (OK, or the problem and the fix) and when it last ran. API:
`POST /v0/account/aws_config/check` (system admin). Messages come from a pure function
`classify_aws_error(exc)`, also used for OCR failures.

| Check | Calls | Catches |
|---|---|---|
| Credentials | `sts:GetCallerIdentity` | wrong keys, no instance role |
| Bucket | `HeadBucket` (region and access), `GetBucketEncryption`, put + delete under `textract/tmp/` | no access, KMS denial, bucket policy requiring an encryption header (section 4) |
| Textract | `GetDocumentTextDetection(JobId=<fake>)` in the bucket's region (`InvalidJobIdException` = OK) | Textract not in the bucket's region, no permission |
| Bedrock | for each enabled Bedrock model: `GetFoundationModelAvailability`; `ListInferenceProfiles` contains the computed profile | model not offered, no access, profile not callable from `bedrock_region` |
| SES (if used) | `GetIdentityVerificationAttributes` | unverified sender |

### 4. KMS (optional)

- **Bucket default encryption SSE-KMS with the customer's key: no DocRouter setting.** The role needs
  `kms:GenerateDataKey` and `kms:Decrypt` on the key (Textract reads with the caller's identity); the key
  policy must allow the role; the key must be in the bucket's region. Recommend S3 Bucket Keys (fewer KMS
  requests, lower cost).
- **Bucket policies requiring headers**: `AWS_S3_SSE=aws:kms` (exists) and new `AWS_S3_SSE_KMS_KEY_ID`
  (sent as `SSEKMSKeyId`), set in `override.env` or by the CloudFormation template. No UI fields.
- **Disk**: encrypted EBS volume with the customer's key, chosen at launch. DocRouter is not involved.
- **Textract output** is read through the API (no S3 output), so no KMS there.
- Not planned: client-side encryption of documents (only relevant if DocRouter is ever hosted by us).

### 5. IAM

`deploy/ami/iam/docrouter-instance-policy.json` (replaces `AmazonTextractFullAccess` in the docs):

- Textract: `StartDocumentTextDetection`, `GetDocumentTextDetection`, `StartDocumentAnalysis`,
  `GetDocumentAnalysis` (resource `*`).
- S3 (whole bucket, ready for the bucket as blob store): `GetObject`, `PutObject`, `DeleteObject`,
  `AbortMultipartUpload`, `ListMultipartUploadParts` on `arn:aws:s3:::BUCKET/*`; `ListBucket` (for
  `HeadBucket`), `GetEncryptionConfiguration`, `ListBucketMultipartUploads` on the bucket.
- Bedrock: `InvokeModel`, `InvokeModelWithResponseStream` on `arn:aws:bedrock:*::foundation-model/*`,
  `arn:aws:bedrock:*:ACCOUNT:inference-profile/*` and `.../application-inference-profile/*`;
  `ListInferenceProfiles`, `GetFoundationModelAvailability` (setup check); `aws-marketplace:ViewSubscriptions`,
  `Subscribe`, `Unsubscribe` (subscriptions of models sold through AWS Marketplace). A model whose
  subscription is not active (`agreementAvailability` NOT_AVAILABLE) is a note in the setup check, fixed by
  running it once in the Bedrock console; whether a call from DocRouter also subscribes is not known.
- Optional: `kms:GenerateDataKey`, `kms:Decrypt` on the bucket's key; `ses:SendEmail`,
  `ses:GetIdentityVerificationAttributes` on the verified identity.
- **One identity**: with an IAM user's keys, DocRouter assumes the app role (`<name>-user` -> `<name>-role`)
  for every AWS call, Bedrock included (temporary credentials passed to LiteLLM). The policy goes on the
  role; the user only needs `sts:AssumeRole`. Terraform (`analytiq-terraform/modules/docrouter`): move the
  user's Bedrock and Marketplace statements to the role, replace `AmazonTextractFullAccess` and
  `AmazonSESFullAccess` with the actions above, narrow the bucket policy's `s3:*`; apply after the DocRouter
  version that passes the role's credentials to Bedrock is deployed.

### 6. CloudFormation delivery

`deploy/ami/cloudformation/docrouter.yaml`, an "AMI with CloudFormation" delivery option. In the stack's
region (= instance region = bucket region):

- S3 bucket: SSE-S3 (or SSE-KMS with `KmsKeyArn`, Bucket Key on), public access blocked, ownership
  enforced, lifecycle rule deleting `textract/tmp/` after 1 day;
- IAM role and instance profile with the section 5 policy (KMS / SES parts by parameter);
- security group: 443 and 80 from `AllowedCidr`; **SSH (22) always open**, from `SshCidr` (defaults to
  `AllowedCidr`; set it to the admins' network to narrow it); `KeyName` (EC2 key pair) for SSH logins;
- EC2 instance: IMDSv2, encrypted root volume (customer key optional), role attached; bucket name (and
  KMS header settings if needed) written to `/etc/docrouter/override.env` through user data;
- outputs: site URL, instance ID (first password), bucket name.

Parameters: `InstanceType` (dropdown; `AllowedValues` = the listing's priced instance types, default
`m6i.xlarge`), `DiskSizeGiB` (root disk, default 100, min 30), VPC and subnet, `AllowedCidr`, `SshCidr`,
`KeyName`, `KmsKeyArn` (optional), Bedrock scope, SES on/off. Validated with `cfn-lint`. The listing needs an
architecture diagram; Marketplace test-launches the stack with the default parameters.

- **Template written** (`deploy/ami/cloudformation/docrouter.yaml`, `cfn-lint` clean, policy tested against the
  policy file). Per the Marketplace seller guide: the AMI is a parameter (`ImageId`, `AWS::EC2::Image::Id`)
  that Marketplace replaces per Region; no default CIDR for SSH; parameters grouped with
  `AWS::CloudFormation::Interface`; a new VPC by default (an existing VPC and subnet optional); the
  architecture diagram must be exactly 1560x878 px with the current AWS icons; the template must launch in
  every Region of the product. Not an Auto Scaling group (recommended by the guide even for one node): data
  is on the instance's root disk, a replacement would start empty. Stack termination protection is set at
  create time (console or `--enable-termination-protection`), not in the template. Not yet launched:
  `make tests-aws-cfn` (needs the v55.0.7 AMI).

### 7. Lifecycle

**Uninstall: delete the stack.** It removes the instance (and its root disk with all data), role, security
group and bucket.

- Termination protection on the stack and the instance: deleting needs a deliberate step.
- The deployment guide says: run `sudo docrouter-backup` and copy the file off (or snapshot the volume)
  before deleting.
- A non-empty bucket stops the delete ("bucket not empty"); normally empty (OCR staging, 1-day lifecycle
  rule). Guide: empty it and retry. No Lambda helper.
- A KMS key created by the template has `DeletionPolicy: Retain` (deleting it would make snapshots and
  backups encrypted with it unreadable); the guide explains scheduling its deletion by hand.
- Not removed by the stack: the Marketplace subscription (cancel in Manage subscriptions), manual
  snapshots and backups, Bedrock model access settings.

**Template updates** (a new template per product version; buyers opt in with Update stack):

- Additive only: new permissions, resources, parameters with defaults; nothing renamed or removed.
- Never upgrade DocRouter through the stack: `ImageId` stays as created (a changed AMI would replace the
  instance and delete its disk); the application is upgraded in place with `docrouter-upgrade`.
- Disk size is a launch-time choice: changing `DiskSizeGiB` in an update would replace the instance. To
  grow the disk: EC2 console Modify volume (online), then `sudo docrouter-disk-grow`.
- Instance type changes through Update stack are fine (stop/start, data kept, a few minutes of downtime).
- Tested by `make tests-aws-cfn`: create a stack with version N, update to N+1, check the instance was not
  replaced and the data is intact; also that a `DiskSizeGiB` change shows as a replacement in the change set.

**Data stays on the root disk** (decided 2026-12-12; no separate data volume).

### 8. `docrouter-disk-grow` (AMI command)

`sudo docrouter-disk-grow` grows the root partition and filesystem to the volume's current size after the
volume was enlarged in the EC2 console (Modify volume): finds the root device (`findmnt /`), runs
`growpart` and `resize2fs` (ext4; `xfs_growfs` if XFS), prints sizes before and after, and does nothing when
there is no free space to claim. No AWS API calls (no extra IAM permissions; the AMI has no AWS CLI). Online,
no restart. Installed with the other `docrouter-*` commands (`docrouter-upgrade` now links every
`docrouter-*` command, so later additions reach upgraded instances; an instance upgraded from v55 by v55's
own upgrade script runs it as `/opt/docrouter/docrouter-disk-grow` until its next upgrade). Tests:
`disk-grow-test.sh` (loop devices, ext4 and XFS), `install-test.sh` (installed; refuses a root that is not
a partition), `instance-test.sh` (modify the volume +2 GiB, run the command, check `df`). **Done.**

## Phases

| Phase | Content | Unlocks |
|---|---|---|
| 0 | Default model setting, `default_model()` / `resolve_model()`, silent fallback (a + b), `is_model_gone_error`, no hard-coded `gpt-4o-mini` default (code, agent, help) | `gpt-4o-mini` retirement; Bedrock-only installs |
| 1 | `docrouter-disk-grow` (section 8), `region` / `bedrock_region` / `bedrock_scope`, firstboot `AWS_REGION`, Textract in the bucket's region, setup check (button, save, startup), `classify_aws_error`, IAM policy file, `AWS_S3_SSE_KMS_KEY_ID` | Any region besides `us-east-1`; KMS buckets |
| 2 | Catalog marks, `bedrock_invoke_id`, prefix stripping for old names, Converse routing, new GPT-OSS / GPT-6.x / Mistral models, Bedrock checks in the setup check | Bedrock outside the US; more model families |
| 3 | CloudFormation template (lifecycle rules, section 7), architecture diagram, `make tests-aws-live`, `make tests-aws-cfn` (create + update), test launch in `eu-west-1` with and without a KMS bucket | Automatic setup for buyers |
| 4 | New version with **both** delivery options, standalone AMI (kept) and AMI with CloudFormation; listing regions per the decisions above | Selling outside `us-east-1` |

## Testing

- **Pure functions, table-driven unit tests**: `resolve_model`, `default_model`, `resolve_regions`,
  `bedrock_invoke_id` (e.g. `("anthropic.claude-sonnet-4-6", "eu-west-1", "geo")` ->
  `"eu.anthropic.claude-sonnet-4-6"`), prefix stripping, `is_model_gone_error`, `classify_aws_error`.
- **Recorded responses**: botocore Stubber for the setup check (KMS denial, bucket-policy denial, no
  Textract endpoint, bad credentials); the exact error shapes LiteLLM raises for "model not found" and
  "invalid model identifier" (fallback b).
- **Live suite, run by hand**: `make tests-aws-live`, against the test account (930338548263), before a
  release and whenever the catalog or regions change. Not in CI (needs `aws sso login --profile
  analytiq-test-admin`; about 30 to 40 tiny calls, a few cents).
  - **AWS setup**: Textract probe; bucket put/delete with and without a KMS bucket; `HeadBucket` without
    `s3:ListBucket` still returns the bucket's region (403 with `x-amz-bucket-region`).
  - **Every Bedrock model in the catalog** (the whole available list, not only enabled ones), in
    `us-east-1` and `eu-west-1`, with scope `global` (and `geo` where it yields a different ID):
    - chat models: one Converse call through LiteLLM, the same way extraction prompts are sent, with a
      small JSON schema (e.g. "Extract the invoice number and total from: Invoice 123, total $45.60";
      schema `invoice_number` string, `total` number, both required, no other fields). Checks: the call
      succeeds (ID, access, profile callable from the region); the answer is valid JSON matching the schema;
      the values are right;
    - embedding models: one embedding call; the vector has the expected length;
    - models marked as accepting PDFs: one call with a one-page test PDF.
  - **Output**: a table per region and model (ID called, call, valid JSON, matches schema, values).
    **Fails** if a catalog model cannot be called or a model marked as supporting structured output does
    not return matching JSON. A model not offered in a region is reported as "not available there" (the
    catalog records where it works), not as a failure.
  - Does not judge extraction quality on real documents; enabling a model by default still needs that.
- `instance-test.sh` gains a region check (Textract OCR in the instance's region) for phase 3.

## Open questions

- GPT-6.x agreement status `NOT_AVAILABLE` (seller account) and gpt-oss-120b structured output: settle
  with one Converse call per model (first run of `make tests-aws-live`) before enabling them by default.

## To do (documentation)

- Deployment guide: Bedrock `global.` profiles may serve requests outside the instance's geography; how to
  switch to `geo`. The bucket's region determines Textract's region. KMS is optional and how to set it up.
