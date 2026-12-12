import React, { useState, useEffect, useMemo } from 'react';
import { DocRouterAccountApi } from '@/utils/api';
import { getApiErrorMsg } from '@/utils/api';
import { AWSConfig, AWSSetupCheck } from '@docrouter/sdk';
import { FormDialog } from '@/components/FormDialog';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { formatLocalDate } from '@/utils/date';

const STATUS_STYLE: Record<string, string> = {
  ok: 'text-green-700',
  warning: 'text-yellow-700',
  failed: 'text-destructive',
  skipped: 'text-muted-foreground',
};
const STATUS_LABEL: Record<string, string> = { ok: 'OK', warning: 'Note', failed: 'Problem', skipped: 'Skipped' };

/** One line per check: OK, or the problem and the fix. */
const SetupCheckResult: React.FC<{ result: AWSSetupCheck }> = ({ result }) => (
  <div className="space-y-2" data-testid="aws-setup-check">
    <p className="text-sm">
      <b>{result.ok ? 'AWS setup works.' : 'AWS setup has problems.'}</b>{' '}
      <span className="text-muted-foreground">Checked {formatLocalDate(String(result.checked_at))}.</span>
    </p>
    <ul className="space-y-1.5 text-sm">
      {result.checks.map((check, i) => (
        <li key={`${check.name}-${i}`}>
          <span className={`font-medium ${STATUS_STYLE[check.status] ?? ''}`}>{STATUS_LABEL[check.status] ?? check.status}</span>{' '}
          <span className="font-medium">{check.name}:</span> {check.detail}
          {check.fix ? <div className="ml-4 text-muted-foreground">Fix: {check.fix}</div> : null}
        </li>
      ))}
    </ul>
  </div>
);

const CREDENTIALS = [
  { value: 'instance_role', label: "EC2 instance IAM role (no keys stored)" },
  { value: 'access_keys', label: "Access keys of an IAM user" },
];

const SCOPES = [
  { value: 'global', label: 'Global (any region; the default)' },
  { value: 'geo', label: 'Geography (US, EU or APAC only)' },
];

const AWSConfigManager: React.FC = () => {
  const docRouterAccountApi = useMemo(() => new DocRouterAccountApi(), []);
  const [config, setConfig] = useState<AWSConfig | null>(null);
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [credentialsMode, setCredentialsMode] = useState<'access_keys' | 'instance_role'>('instance_role');
  const [accessKeyId, setAccessKeyId] = useState('');
  const [secretAccessKey, setSecretAccessKey] = useState('');
  const [s3BucketName, setS3BucketName] = useState('');
  const [region, setRegion] = useState('');
  const [bedrockRegion, setBedrockRegion] = useState('');
  const [bedrockScope, setBedrockScope] = useState('global');
  const [error, setError] = useState<string | null>(null);
  const [checkResult, setCheckResult] = useState<AWSSetupCheck | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);

  useEffect(() => {
    const getConfig = async () => {
      try {
        const response = await docRouterAccountApi.getAWSConfig();
        setConfig(response);
        setCheckResult(response.setup_check ?? null);
      } catch (error) {
        console.error('Error fetching AWS configuration:', error);
      }
    };

    getConfig();
  }, [docRouterAccountApi]);

  // Stored keys: the Access Key ID is shown and kept; an empty secret keeps the stored one.
  const storedKeyId = config?.credentials === 'access_keys' ? config.access_key_id : '';
  const keepsStoredSecret = accessKeyId.trim() !== '' && accessKeyId.trim() === storedKeyId;

  const handleEditCredentials = () => {
    setCredentialsMode(config?.credentials === 'access_keys' ? 'access_keys' : 'instance_role');
    setAccessKeyId(storedKeyId);
    setSecretAccessKey('');
    // Preserve existing S3 bucket name if available, otherwise leave empty for new config
    setS3BucketName(config?.s3_bucket_name || '');
    setRegion(config?.region || '');
    setBedrockRegion(config?.bedrock_region || '');
    setBedrockScope(config?.bedrock_scope || 'global');
    setEditModalOpen(true);
  };

  const runCheck = async () => {
    setChecking(true);
    setCheckError(null);
    try {
      setCheckResult(await docRouterAccountApi.checkAWSConfig());
      setConfig(await docRouterAccountApi.getAWSConfig());
    } catch (error: unknown) {
      setCheckError(getApiErrorMsg(error) || 'The AWS setup check could not run.');
    } finally {
      setChecking(false);
    }
  };

  const handleSaveConfig = async () => {
    setError(null);
    try {
      const useKeys = credentialsMode === 'access_keys';
      await docRouterAccountApi.createAWSConfig({
        credentials: credentialsMode,
        access_key_id: useKeys ? accessKeyId.trim() : '',
        secret_access_key: useKeys ? secretAccessKey.trim() : '',
        s3_bucket_name: s3BucketName,
        region: region.trim(),
        bedrock_region: bedrockRegion.trim(),
        bedrock_scope: bedrockScope === 'geo' ? 'geo' : '',
      });
      setEditModalOpen(false);
      // Refresh the configuration, then check the new setup.
      const response = await docRouterAccountApi.getAWSConfig();
      setConfig(response);
      void runCheck();
    } catch (error: unknown) {
      const apiErrorMessage = getApiErrorMsg(error);
      const errorMessage = apiErrorMessage || 'An error occurred while saving the AWS configuration. Please try again.';

      setError(errorMessage);
    }
  };

  const configured = Boolean(config?.s3_bucket_name);
  const eff = config?.effective_regions;
  const usesInstanceRole = configured && !config?.access_key_id;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 space-y-0">
          <CardTitle className="text-lg">AWS configuration</CardTitle>
          <div className="flex gap-2">
            {config ? (
              <Button type="button" variant="outline" onClick={() => void runCheck()} disabled={checking}>
                {checking ? 'Checking…' : 'Check AWS setup'}
              </Button>
            ) : null}
            <Button type="button" onClick={handleEditCredentials}>
              {config ? 'Edit configuration' : 'Add configuration'}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">

        <div className="mb-3 space-y-2 text-sm text-gray-600">
          <p>
            <b>On EC2</b> (including the AWS Marketplace AMI): attach an IAM role to the instance and leave the access
            keys empty. DocRouter then uses the instance role; no keys are stored. <b>Elsewhere</b>: enter an IAM
            user&apos;s access keys. DocRouter first tries to assume the app role named after the user
            (<code>name-user</code> → <code>name-role</code>, needs <code>sts:AssumeRole</code>) and otherwise uses the
            user&apos;s own permissions.
          </p>
          <p>
            Permissions for the role or user: the policy in <code>deploy/ami/iam/docrouter-instance-policy.json</code>{' '}
            (Textract; <code>s3:GetObject</code>, <code>s3:PutObject</code>, <code>s3:DeleteObject</code> under{' '}
            <code>textract/tmp/</code> in the bucket, where Textract&apos;s input is staged and deleted after OCR;
            Bedrock). For a KMS-encrypted bucket add <code>kms:GenerateDataKey</code> and <code>kms:Decrypt</code> on the
            key; for email through Amazon SES, <code>ses:SendEmail</code>. Documents themselves are stored in
            DocRouter&apos;s database. <b>Check AWS setup</b> shows what works and what is missing.
          </p>
        </div>

        <p className="text-sm">
          <b>Status:</b>{' '}
          {configured ? (
            <span className="text-green-600">
              Configured{usesInstanceRole ? ' (instance IAM role)' : ' (access keys)'}
            </span>
          ) : (
            <span className="text-yellow-600">Not configured</span>
          )}
        </p>
        {configured && config && (
          <div className="mt-4 text-sm space-y-1 font-mono text-gray-800">
            {usesInstanceRole ? (
              <div className="font-sans text-gray-600">Credentials: the EC2 instance&apos;s IAM role</div>
            ) : (
              <>
                <div className="break-all">
                  <span className="text-gray-500">Access Key ID:</span> {config.access_key_id}
                </div>
                <div>
                  <span className="text-gray-500">Secret Access Key:</span>{' '}
                  <span>{config.secret_access_key || '•'.repeat(40)}</span>
                </div>
              </>
            )}
            <div className="break-all">
              <span className="text-gray-500">S3 Bucket Name:</span> {config.s3_bucket_name}
            </div>
          </div>
        )}
        {configured && eff && (
          <div className="mt-4 space-y-1 text-sm" data-testid="aws-regions">
            <div className="font-medium">Regions</div>
            <div>
              <span className="text-gray-500">S3 and Textract:</span> {eff.textract}{' '}
              <span className="text-gray-500">
                {eff.bucket_region ? "(the bucket's region)" : "(the bucket's region is checked at the first OCR run)"}
              </span>
            </div>
            <div>
              <span className="text-gray-500">Amazon SES:</span> {eff.ses}
              {!config?.region ? <span className="text-gray-500"> (default)</span> : null}
            </div>
            <div>
              <span className="text-gray-500">Bedrock:</span> {eff.bedrock},{' '}
              {eff.bedrock_scope === 'geo' ? 'geography' : 'global'} inference profiles
            </div>
          </div>
        )}
        {checkError ? <p className="text-sm text-destructive">{checkError}</p> : null}
        {configured && checkResult && !checking ? (
          <div className="mt-4 border-t pt-4">
            <SetupCheckResult result={checkResult} />
          </div>
        ) : null}
        </CardContent>
      </Card>

      <Card className="border-primary/30 bg-primary-soft">
        <CardContent className="flex min-h-11 items-center py-0 text-sm text-foreground">
          This configures your own installation; DocRouter&apos;s hosted service manages its own AWS settings.
        </CardContent>
      </Card>

      {editModalOpen ? (
        <FormDialog
          title="Edit AWS configuration"
          description="Required fields are marked with *."
          submitLabel="Save"
          submitDisabled={
            !s3BucketName.trim() ||
            (credentialsMode === 'access_keys' &&
              (!accessKeyId.trim() || (!secretAccessKey.trim() && !keepsStoredSecret)))
          }
          error={error}
          onSubmit={() => void handleSaveConfig()}
          onClose={() => {
            setEditModalOpen(false)
            setError(null)
          }}
        >
          <FieldGroup>
            <Field>
              <FieldLabel>Credentials</FieldLabel>
              <Select
                value={credentialsMode}
                items={CREDENTIALS}
                onValueChange={(next) => setCredentialsMode(next === 'access_keys' ? 'access_keys' : 'instance_role')}
              >
                <SelectTrigger aria-label="Credentials" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {CREDENTIALS.map((c) => (
                    <SelectItem key={c.value} value={c.value}>
                      {c.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {credentialsMode === 'instance_role' && storedKeyId ? (
                <FieldDescription>Saving removes the stored access keys.</FieldDescription>
              ) : null}
            </Field>
            {credentialsMode === 'access_keys' ? (
              <>
                <Field>
                  <FieldLabel htmlFor="accessKeyId">Access key ID *</FieldLabel>
                  <Input
                    id="accessKeyId"
                    type="text"
                    value={accessKeyId}
                    onChange={(e) => setAccessKeyId(e.target.value)}
                    autoFocus
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="secretKey">
                    Secret access key{keepsStoredSecret ? '' : ' *'}
                  </FieldLabel>
                  <Input
                    id="secretKey"
                    type="password"
                    value={secretAccessKey}
                    onChange={(e) => setSecretAccessKey(e.target.value)}
                    placeholder={keepsStoredSecret ? '••••••••' : ''}
                  />
                  {keepsStoredSecret ? (
                    <FieldDescription>Stored. Leave empty to keep it, or enter a new one.</FieldDescription>
                  ) : storedKeyId ? (
                    <FieldDescription>A new access key ID needs its secret access key.</FieldDescription>
                  ) : null}
                </Field>
              </>
            ) : null}
            <Field>
              <FieldLabel htmlFor="s3BucketName">S3 bucket name *</FieldLabel>
              <Input
                id="s3BucketName"
                type="text"
                value={s3BucketName}
                onChange={(e) => setS3BucketName(e.target.value)}
                placeholder="my-s3-bucket"
              />
              <FieldDescription>S3 and Textract always run in the bucket&apos;s region.</FieldDescription>
            </Field>
            <Field>
              <FieldLabel htmlFor="awsRegion">Region</FieldLabel>
              <Input
                id="awsRegion"
                type="text"
                value={region}
                onChange={(e) => setRegion(e.target.value)}
                placeholder={`Default: ${config?.effective_regions && !config.region ? config.effective_regions.region : 'the instance\'s region, else us-east-1'}`}
              />
              <FieldDescription>For Amazon SES, and the default for Bedrock.</FieldDescription>
            </Field>
            <Field>
              <FieldLabel htmlFor="bedrockRegion">Bedrock region</FieldLabel>
              <Input
                id="bedrockRegion"
                type="text"
                value={bedrockRegion}
                onChange={(e) => setBedrockRegion(e.target.value)}
                placeholder={`Default: ${config?.effective_regions && !config.bedrock_region ? config.effective_regions.bedrock : 'the region above'}`}
              />
            </Field>
            <Field>
              <FieldLabel>Bedrock inference profiles</FieldLabel>
              <Select value={bedrockScope} items={SCOPES} onValueChange={(next) => setBedrockScope((next as string) || 'global')}>
                <SelectTrigger aria-label="Bedrock inference profiles" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {SCOPES.map((s) => (
                    <SelectItem key={s.value} value={s.value}>
                      {s.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <FieldDescription>
                Global profiles route each request to any AWS region with capacity; geography profiles keep requests
                within the US, EU or APAC (for data residency).
              </FieldDescription>
            </Field>
          </FieldGroup>
        </FormDialog>
      ) : null}
    </div>
  );
};

export default AWSConfigManager;
