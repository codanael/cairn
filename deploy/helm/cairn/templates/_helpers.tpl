{{- define "cairn.labels" -}}
app.kubernetes.io/name: cairn-api
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Values.image.tag | quote }}
app.kubernetes.io/part-of: cairn
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}
{{- define "cairn.selector" -}}
app.kubernetes.io/name: cairn-api
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}
{{- define "cairn.image" -}}
{{ required "image.repository is required" .Values.image.repository }}:{{ required "image.tag is required" .Values.image.tag }}
{{- end }}
{{- /* Restricted-v2 friendly: OpenShift picks the uid. */ -}}
{{- define "cairn.podSecurity" -}}
runAsNonRoot: true
seccompProfile:
  type: RuntimeDefault
{{- end }}
{{- define "cairn.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end }}
{{- /* The environment of every Cairn process, without its service name. */ -}}
{{- define "cairn.envCommon" -}}
- name: CAIRN_DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ .Values.database.secretName }}
      key: {{ .Values.database.secretKey }}
- name: CAIRN_LOG_LEVEL
  value: {{ .Values.logLevel | quote }}
{{- with .Values.otlpEndpoint }}
- name: OTEL_EXPORTER_OTLP_ENDPOINT
  value: {{ . | quote }}
{{- end }}
{{- /* The API checks a webhook address on save, the worker at every call: both read the same allow list. */ -}}
{{- with .Values.webhooks.allowedHosts }}
- name: CAIRN_WEBHOOK_ALLOWED_HOSTS
  value: {{ . | quote }}
{{- end }}
{{- with .Values.webhooks.deniedNets }}
- name: CAIRN_WEBHOOK_DENIED_NETS
  value: {{ . | quote }}
{{- end }}
{{- with .Values.webhooks.allowedPorts }}
- name: CAIRN_WEBHOOK_ALLOWED_PORTS
  value: {{ . | quote }}
{{- end }}
{{- with .Values.webhooks.publicUrl }}
- name: CAIRN_PUBLIC_URL
  value: {{ . | quote }}
{{- end }}
{{- /* The API says whether email is set up (and checks the settings at start), the worker sends: both read them. */ -}}
{{- with .Values.email.host }}
- name: CAIRN_SMTP_HOST
  value: {{ . | quote }}
- name: CAIRN_SMTP_PORT
  value: {{ $.Values.email.port | quote }}
- name: CAIRN_SMTP_TLS
  value: {{ $.Values.email.tls | quote }}
- name: CAIRN_SMTP_FROM
  value: {{ required "email.from is required with email.host" $.Values.email.from | quote }}
{{- with $.Values.email.user }}
- name: CAIRN_SMTP_USER
  value: {{ . | quote }}
{{- end }}
{{- end }}
{{- end }}
{{- /* The API and its Jobs. The worker serves no HTTP, so it gets no sign-in settings. */ -}}
{{- define "cairn.env" -}}
{{ include "cairn.envCommon" . }}
- name: OTEL_SERVICE_NAME
  value: cairn-api
- name: CAIRN_AUTH_MODE
  value: {{ required "auth.mode is required: oidc or open" .Values.auth.mode | quote }}
{{- if eq .Values.auth.mode "oidc" }}
- name: CAIRN_OIDC_ISSUER
  value: {{ required "auth.issuer is required with auth.mode oidc" .Values.auth.issuer | quote }}
- name: CAIRN_OIDC_AUDIENCE
  value: {{ required "auth.audience is required with auth.mode oidc" .Values.auth.audience | quote }}
{{- with .Values.auth.clientId }}
- name: CAIRN_OIDC_CLIENT_ID
  value: {{ . | quote }}
{{- end }}
{{- end }}
{{- end }}
{{- /* The CA file of PostgreSQL (database.caBundle): the URI names it with sslrootcert. Own folder, so it never meets the other CA bundles. */ -}}
{{- define "cairn.dbCaMount" -}}
- name: database-ca
  mountPath: /etc/cairn/db-ca
  readOnly: true
{{- end }}
{{- define "cairn.dbCaVolume" -}}
- name: database-ca
  configMap:
    name: {{ .Values.database.caBundle.configMap }}
{{- end }}
