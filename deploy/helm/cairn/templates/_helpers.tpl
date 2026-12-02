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
{{- define "cairn.env" -}}
- name: CAIRN_DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ .Values.database.secretName }}
      key: {{ .Values.database.secretKey }}
- name: CAIRN_LOG_LEVEL
  value: {{ .Values.logLevel | quote }}
- name: OTEL_SERVICE_NAME
  value: cairn-api
{{- with .Values.otlpEndpoint }}
- name: OTEL_EXPORTER_OTLP_ENDPOINT
  value: {{ . | quote }}
{{- end }}
{{- end }}
