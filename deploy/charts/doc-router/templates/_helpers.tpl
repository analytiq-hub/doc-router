{{/*
Expand the name of the chart.
*/}}
{{- define "doc-router.name" -}}
{{- .Chart.Name }}
{{- end }}

{{/*
Common labels applied to all resources.
*/}}
{{- define "doc-router.labels" -}}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
app.kubernetes.io/name: {{ include "doc-router.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/* The blob store backend: s3 or local (storage.backend). */}}
{{- define "doc-router.blobBackend" -}}
{{- $b := .Values.storage.backend | default "s3" -}}
{{- if not (has $b (list "s3" "local")) -}}
{{- fail (printf "storage.backend must be s3 or local, not %q" $b) -}}
{{- end -}}
{{- $b -}}
{{- end -}}

{{/* The PersistentVolumeClaim of a local blob store. */}}
{{- define "doc-router.blobClaim" -}}
{{- .Values.storage.local.existingClaim | default "doc-router-blobs" -}}
{{- end -}}
