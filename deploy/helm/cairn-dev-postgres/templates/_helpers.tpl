{{- define "devpg.labels" -}}
app.kubernetes.io/name: cairn-dev-postgres
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/part-of: cairn
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}
{{- define "devpg.selector" -}}
app.kubernetes.io/name: cairn-dev-postgres
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}
