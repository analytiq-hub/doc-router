'use client'

import React, { useCallback, useEffect, useMemo, useState } from 'react'
import type { EmailSettings, SmtpSecurity } from '@docrouter/sdk'
import { toast } from 'sonner'

import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useAppSession } from '@/contexts/AppSessionContext'
import { DocRouterAccountApi, getApiErrorMsg } from '@/utils/api'

const SECURITY_OPTIONS: { value: SmtpSecurity; label: string }[] = [
  { value: 'starttls', label: 'STARTTLS (usually port 587)' },
  { value: 'ssl', label: 'SSL/TLS (usually port 465)' },
  { value: 'none', label: 'None (unencrypted)' },
]

const TRANSPORT_LABEL: Record<string, string> = {
  smtp: 'SMTP',
  ses: 'Amazon SES',
  none: 'Not configured',
}

type FormState = {
  host: string
  port: string
  security: SmtpSecurity
  username: string
  password: string
  from_email: string
}

const EMPTY_FORM: FormState = { host: '', port: '587', security: 'starttls', username: '', password: '', from_email: '' }

/**
 * Settings → Email (sysadmin, Phase 1a): the transport in use, the SMTP server, and a test email.
 * Without email, self-registration is off and invitations are shared as links.
 */
export default function EmailSettingsManager() {
  const api = useMemo(() => new DocRouterAccountApi(), [])
  const { session } = useAppSession()
  const [settings, setSettings] = useState<EmailSettings | null>(null)
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [removeOpen, setRemoveOpen] = useState(false)
  const [testTo, setTestTo] = useState('')
  const [testing, setTesting] = useState(false)

  const apply = useCallback((next: EmailSettings) => {
    setSettings(next)
    const smtp = next.smtp
    setForm(
      smtp
        ? {
            host: smtp.host,
            port: String(smtp.port),
            security: smtp.security,
            username: smtp.username,
            password: '',
            from_email: smtp.from_email,
          }
        : EMPTY_FORM,
    )
  }, [])

  useEffect(() => {
    void api
      .getEmailSettings()
      .then(apply)
      .catch((e) => setError(getApiErrorMsg(e)))
  }, [api, apply])

  useEffect(() => {
    const own = session?.user?.email ?? ''
    if (own.includes('@')) setTestTo((current) => current || own)
  }, [session])

  const set = (key: keyof FormState) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [key]: e.target.value }))

  const save = async () => {
    setError(null)
    setSaving(true)
    try {
      const next = await api.updateSmtpSettings({
        host: form.host.trim(),
        port: Number(form.port) || 587,
        security: form.security,
        username: form.username.trim(),
        // Empty field keeps the stored password; a value replaces it.
        password: form.password ? form.password : null,
        from_email: form.from_email.trim(),
      })
      apply(next)
      toast.success('SMTP settings saved')
    } catch (e) {
      setError(getApiErrorMsg(e))
    } finally {
      setSaving(false)
    }
  }

  const remove = async () => {
    setError(null)
    try {
      apply(await api.deleteSmtpSettings())
      setRemoveOpen(false)
      toast.success('SMTP settings removed')
    } catch (e) {
      setError(getApiErrorMsg(e))
    }
  }

  const sendTest = async () => {
    setError(null)
    setTesting(true)
    try {
      const res = await api.sendTestEmail(testTo.trim())
      toast.success(res.message)
    } catch (e) {
      setError(getApiErrorMsg(e))
    } finally {
      setTesting(false)
    }
  }

  const transport = settings?.transport ?? null
  const forced = settings?.forced_transport ?? null

  return (
    <div className="space-y-4">
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Status</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm">
          <p>
            <b>Sending email via:</b>{' '}
            {transport === null ? (
              <span className="text-muted-foreground">Loading…</span>
            ) : transport === 'none' ? (
              <span className="text-amber-600">{TRANSPORT_LABEL.none}</span>
            ) : (
              <span className="text-green-600">{TRANSPORT_LABEL[transport] ?? transport}</span>
            )}
          </p>
          {forced ? (
            <p className="text-muted-foreground">
              Set by the <code>EMAIL_TRANSPORT</code> environment variable; the settings below do not change it.
            </p>
          ) : null}
          {transport === 'ses' && settings?.ses_from_email ? (
            <p className="text-muted-foreground">Amazon SES sends as {settings.ses_from_email}.</p>
          ) : null}
          {transport === 'none' ? (
            <p className="text-muted-foreground">
              Without email, self-registration is off and invitations are shared as links. Add an SMTP server below
              to send invitation and verification emails.
            </p>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">SMTP server</CardTitle>
        </CardHeader>
        <CardContent>
          <FieldGroup>
            <Field>
              <FieldLabel htmlFor="smtp-host">Host</FieldLabel>
              <Input id="smtp-host" value={form.host} onChange={set('host')} placeholder="smtp.example.com" />
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field>
                <FieldLabel htmlFor="smtp-port">Port</FieldLabel>
                <Input id="smtp-port" type="number" value={form.port} onChange={set('port')} />
                <FieldDescription>Use 587 or 465: outbound port 25 is blocked on EC2 by default.</FieldDescription>
              </Field>
              <Field>
                <FieldLabel htmlFor="smtp-security">Encryption</FieldLabel>
                <Select
                  value={form.security}
                  items={SECURITY_OPTIONS}
                  onValueChange={(v) => v && setForm((f) => ({ ...f, security: v as SmtpSecurity }))}
                >
                  <SelectTrigger id="smtp-security" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {SECURITY_OPTIONS.map((o) => (
                      <SelectItem key={o.value} value={o.value}>
                        {o.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field>
                <FieldLabel htmlFor="smtp-username">Username</FieldLabel>
                <Input id="smtp-username" value={form.username} onChange={set('username')} autoComplete="off" />
              </Field>
              <Field>
                <FieldLabel htmlFor="smtp-password">Password</FieldLabel>
                <Input
                  id="smtp-password"
                  type="password"
                  value={form.password}
                  onChange={set('password')}
                  autoComplete="new-password"
                  placeholder={settings?.smtp?.has_password ? 'Unchanged' : ''}
                />
              </Field>
            </div>
            <Field>
              <FieldLabel htmlFor="smtp-from">From address</FieldLabel>
              <Input id="smtp-from" value={form.from_email} onChange={set('from_email')} placeholder="noreply@example.com" />
            </Field>
            <div className="flex flex-wrap gap-2">
              <Button type="button" onClick={() => void save()} disabled={saving || !form.host.trim()}>
                {saving ? 'Saving…' : 'Save'}
              </Button>
              {settings?.smtp ? (
                <Button type="button" variant="outline" className="text-destructive" onClick={() => setRemoveOpen(true)}>
                  Remove SMTP settings
                </Button>
              ) : null}
            </div>
          </FieldGroup>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Send a test email</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-2">
          <Field className="min-w-64 flex-1">
            <FieldLabel htmlFor="test-to">To</FieldLabel>
            <Input id="test-to" type="email" value={testTo} onChange={(e) => setTestTo(e.target.value)} placeholder="you@example.com" />
          </Field>
          <Button type="button" variant="outline" onClick={() => void sendTest()} disabled={testing || !testTo.trim() || transport === 'none'}>
            {testing ? 'Sending…' : 'Send test email'}
          </Button>
        </CardContent>
      </Card>

      <ConfirmDialog
        open={removeOpen}
        title="Remove SMTP settings"
        message="Email will fall back to Amazon SES if it is configured, otherwise email is turned off."
        confirmLabel="Remove"
        onConfirm={() => void remove()}
        onClose={() => setRemoveOpen(false)}
      />
    </div>
  )
}
