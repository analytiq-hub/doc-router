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

type ServiceKey = 'credentials' | 's3' | 'textract' | 'ses' | 'bedrock';
type CheckItem = AWSSetupCheck['checks'][number];

const STATUS_ICON: Record<string, { mark: string; className: string; label: string }> = {
  ok: { mark: '✓', className: 'text-green-700', label: 'OK' },
  warning: { mark: '!', className: 'text-yellow-700', label: 'Note' },
  failed: { mark: '✗', className: 'text-destructive', label: 'Problem' },
  skipped: { mark: '–', className: 'text-muted-foreground', label: 'Skipped' },
  none: { mark: '·', className: 'text-muted-foreground', label: 'Not checked' },
};
const RANK: Record<string, number> = { failed: 3, warning: 2, skipped: 1, ok: 0 };

/** The worst status of a service's checks ("none" when it has none). */
function serviceStatus(checks: CheckItem[]): string {
  if (!checks.length) return 'none';
  return checks.reduce((worst, c) => ((RANK[c.status] ?? 0) > (RANK[worst] ?? 0) ? c.status : worst), 'ok');
}

/** "arn:aws:sts::123:assumed-role/docrouter-app-role/session" -> "role docrouter-app-role". */
function shortIdentity(detail: string): string {
  const role = detail.match(/assumed-role\/([^/\s]+)/);
  if (role) return `role ${role[1]}`;
  const user = detail.match(/:user\/([^\s]+)/);
  return user ? `user ${user[1]}` : detail;
}

interface ServiceRow {
  key: ServiceKey;
  label: string;
  region: string;
  /** What the service uses, when all its checks are OK (or it was not checked). */
  summary: React.ReactNode;
}

/** One row per AWS service: the region it uses and whether it works; problems with their fix below. */
const ServiceTable: React.FC<{ rows: ServiceRow[]; result: AWSSetupCheck | null; checking: boolean }> = ({
  rows,
  result,
  checking,
}) => (
  <div className="overflow-x-auto" data-testid="aws-services">
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b text-left text-muted-foreground">
          <th className="py-2 pr-4 font-normal">Service</th>
          <th className="py-2 pr-4 font-normal">Region</th>
          <th className="py-2 font-normal">Status</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => {
          const checks = result?.checks.filter((c) => (c.service ?? '') === row.key) ?? [];
          const status = checking ? 'none' : serviceStatus(checks);
          const icon = STATUS_ICON[status];
          const issues = checks.filter((c) => c.status === 'failed' || c.status === 'warning');
          return (
            <tr key={row.key} className="border-b align-top last:border-b-0" data-testid={`aws-service-${row.key}`}>
              <td className="py-2 pr-4 font-medium whitespace-nowrap">{row.label}</td>
              <td className="py-2 pr-4 whitespace-nowrap">{row.region}</td>
              <td className="py-2">
                <span className={`mr-1.5 font-semibold ${icon.className}`} title={icon.label} aria-label={icon.label}>
                  {icon.mark}
                </span>
                {checking ? <span className="text-muted-foreground">Checking…</span> : row.summary}
                {!checking && issues.length ? (
                  <ul className="mt-1 space-y-1">
                    {issues.map((c, i) => (
                      <li key={`${c.name}-${i}`} className={c.status === 'failed' ? 'text-destructive' : 'text-yellow-800'}>
                        {c.detail}
                        {c.fix ? <div className="text-muted-foreground">Fix: {c.fix}</div> : null}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  </div>
);

const CREDENTIALS = [
  { value: 'instance_role', label: 'IAM role from the environment (no keys stored)' },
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
  const usesKeys = config?.credentials === 'access_keys';
  const byService = (key: ServiceKey) => checkResult?.checks.filter((c) => c.service === key && c.status === 'ok') ?? [];
  const okDetail = (key: ServiceKey) => byService(key)[0]?.detail ?? '';
  const bedrockOk = okDetail('bedrock');
  const bedrockChecked = Boolean(checkResult?.checks.some((c) => c.service === 'bedrock'));
  const rows: ServiceRow[] = eff
    ? [
        {
          key: 'credentials',
          label: 'Credentials',
          region: '—',
          summary: (
            <>
              {usesKeys ? `Access keys (${config?.access_key_id})` : 'IAM role from the environment'}
              {okDetail('credentials') ? <span className="text-muted-foreground"> · {shortIdentity(okDetail('credentials'))}</span> : null}
            </>
          ),
        },
        {
          key: 's3',
          label: 'S3 bucket',
          region: eff.s3,
          summary: (
            <>
              {config?.s3_bucket_name}
              {!eff.bucket_region ? <span className="text-muted-foreground"> · region checked at the first OCR run</span> : null}
            </>
          ),
        },
        { key: 'textract', label: 'Textract', region: eff.textract, summary: <span className="text-muted-foreground">in the bucket&apos;s region</span> },
        {
          key: 'ses',
          label: 'Amazon SES',
          region: eff.ses,
          summary: okDetail('ses') ? okDetail('ses') : <span className="text-muted-foreground">only used when email is sent through SES</span>,
        },
        {
          key: 'bedrock',
          label: 'Bedrock',
          region: `${eff.bedrock} (${eff.bedrock_scope === 'geo' ? 'geography' : 'global'})`,
          summary: bedrockOk ? (
            <span title={bedrockOk}>{bedrockOk.split(':')[0]}</span>
          ) : bedrockChecked ? null : (
            <span className="text-muted-foreground">checked when the Bedrock provider is enabled</span>
          ),
        },
      ]
    : [];

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 space-y-0">
          <CardTitle className="text-lg">AWS</CardTitle>
          <div className="flex gap-2">
            {configured ? (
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
          {configured ? (
            <>
              <ServiceTable rows={rows} result={checkResult} checking={checking} />
              <p className="text-xs text-muted-foreground">
                {checkResult
                  ? `${checkResult.ok ? 'AWS setup works.' : 'AWS setup has problems.'} Checked ${formatLocalDate(String(checkResult.checked_at))}.`
                  : 'Not checked yet: click Check AWS setup.'}
              </p>
            </>
          ) : (
            <p className="text-sm text-muted-foreground">
              Not configured. Add the S3 bucket and how DocRouter signs in to AWS.
            </p>
          )}
          {checkError ? <p className="text-sm text-destructive">{checkError}</p> : null}

          <details className="text-sm text-muted-foreground">
            <summary className="cursor-pointer select-none text-foreground">How to set up AWS</summary>
            <div className="mt-2 space-y-2">
              <p>
                <b>IAM role from the environment</b>: the EC2 instance profile (including the AWS Marketplace AMI), EKS
                Pod Identity or IRSA, or an AWS profile on this machine; no keys are stored. <b>Access keys</b>: an IAM
                user&apos;s keys. DocRouter
                first tries to assume the app role named after the user (<code>name-user</code> → <code>name-role</code>,
                needs <code>sts:AssumeRole</code>) and otherwise uses the user&apos;s own permissions.
              </p>
              <p>
                Permissions: the policy in <code>deploy/ami/iam/docrouter-instance-policy.json</code> (Textract; objects
                in the bucket, where Textract&apos;s input is staged under <code>textract/tmp/</code>; Bedrock). With
                access keys, attach it to the app role and give the user only <code>sts:AssumeRole</code>. For a
                KMS-encrypted bucket add <code>kms:GenerateDataKey</code> and <code>kms:Decrypt</code> on the key; for
                email through Amazon SES, <code>ses:SendEmail</code>.
              </p>
              <p>
                Regions: S3 and Textract run in the bucket&apos;s region; SES and Bedrock in the region set in the
                configuration (default: the instance&apos;s region). This configures your own installation; DocRouter&apos;s
                hosted service manages its own AWS settings.
              </p>
            </div>
          </details>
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
              {credentialsMode === 'instance_role' ? (
                <FieldDescription>
                  EC2 instance profile, EKS Pod Identity or IRSA, or an AWS profile on this machine.
                  {storedKeyId ? ' Saving removes the stored access keys.' : ''}
                </FieldDescription>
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
