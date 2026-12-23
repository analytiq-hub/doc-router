# DocRouter Community Edition: AWS Marketplace release notes

One section per version submitted, newest first: `uv run aws-marketplace submit vX.Y.Z` sends the text
under `## vX.Y.Z` as is (30,000 characters at most). Write the section before submitting. Versions before
v55.0.7 were entered in the portal.

## Next release (draft: rename to the version before submitting)

- Documents, OCR results and flow files are now kept in the stack's S3 bucket (under `prod/`) instead of the database. Files from earlier versions must be moved right after upgrading: until then they cannot be opened. To move them: `sudo docker compose -f docker-compose.embedded.yml -f docker-compose.ami.yml --env-file .env exec backend sh -c "cd /app/packages/python && python -m analytiq_data.blobstore.cli migrate --from gridfs --to s3"` in `/opt/docrouter`; after checking with `... status`, `... purge --from gridfs` frees the database's space.
- Textract reads each stored PDF where it is, with no temporary copy.
- System > AWS shows the bucket (set by the stack) instead of letting it be edited.
- Backups: `docrouter-backup` saves the database; the documents are in the bucket, which deleting the stack keeps while it holds files.
- The standalone AMI delivery option is no longer offered: new installs use the CloudFormation template, which creates the S3 bucket. Instances launched from the standalone AMI: before upgrading, add `AWS_S3_BUCKET_NAME=<your bucket>` (the bucket System > AWS shows) to `/etc/docrouter/override.env`; without it this version does not start, and its error names the bucket to add.
- Flows: running an unsaved graph, testing triggers, listening on the test webhook URL and the editor's chat test now need edit rights (config.write); expressions can read only `.json`, `.binary` and `.output` of node outputs; a webhook's IP allowlist trusts `X-Forwarded-For` only from the configured number of proxies.

## v56.0.1

- Organizations are now called teams, everywhere: the UI, the API and the documentation.
- API: `/v0/orgs/{organization_id}/...` is now `/v0/teams/{team_id}/...`, `/v0/account/organizations` is `/v0/account/teams`, and requests and responses use `team_id`. The old paths and names no longer work: update API clients, the SDKs (TypeScript SDK 3.0.0, Python SDK 0.2.0) and the MCP server (2.0.0). Existing API tokens keep working; new team tokens start with `doc_team_`.
- Environment variables: `DOCROUTER_TEAM_ID` and `DOCROUTER_TEAM_API_TOKEN` (SDKs, MCP server) and `MAX_TEAMS_PER_USER` and `MAX_TOTAL_TEAMS` (server) replace the `ORG` / `ORGANIZATIONS` names, which are no longer read.
- Knowledge bases work differently. A knowledge base is now a saved search scope (tags, cases, documents, metadata, dates) over one index per team; a document is indexed once, however many knowledge bases include it. Documents are indexed when a search first needs them (with a confirmation before a large OCR) and their passages are removed after 30 days unused; a kept tag keeps its documents indexed. Existing knowledge bases keep their name, prompt and tags, and are indexed again when first searched.
- New Search page: search or chat over any set of documents (by case, tags, document fields or upload dates), and save it as a knowledge base. Chat history stays in the browser.
- Search results show one card per match: whether it was found by its words, its meaning or both, the words searched highlighted, and the whole passage and the text around it on request.
- A knowledge base's page has Documents, Search and Chat tabs; Documents shows whether each document is indexed, and its passages. A case's page has Search and Chat tabs too, and a document's Info tab shows its index status.
- Knowledge base settings are per team (Settings > Team > Knowledge base): embedding model (Amazon Titan Text Embeddings V2 on Bedrock by default, through the instance role; Cohere Embed v4 or OpenAI's models can be chosen), passage size, page limits, kept tags.
- Prompts choose a knowledge base, optionally limited to the document's case.
- The database is updated in place at the first start: take a backup first (`sudo docrouter-backup`, which `docrouter-upgrade` does for you).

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
