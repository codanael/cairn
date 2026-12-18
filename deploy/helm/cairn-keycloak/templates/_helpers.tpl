{{- define "kc.labels" -}}
app.kubernetes.io/name: cairn-keycloak
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/part-of: cairn
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}
{{- define "kc.selector" -}}
app.kubernetes.io/name: cairn-keycloak
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}
{{- /* One demo user per Cairn role (ADR 0007). The names are also in files/cairn-realm.json. */ -}}
{{- define "kc.demoUsers" -}}
demo-admin: admin
demo-po: product-owner
demo-ops: operator
demo-risk: risk-manager
demo-rssi: rssi
demo-it: it-manager
demo-importer: importer
{{- end }}
{{- /* Environment variable that carries a demo user's password into the realm file: demo-po -> CAIRN_DEMO_PO_PASSWORD. */ -}}
{{- define "kc.demoEnv" -}}
CAIRN_{{ . | upper | replace "-" "_" }}_PASSWORD
{{- end }}
{{- /*
A secret value made once, then kept: the value already in the Secret if there is one, else a new random one.
Keycloak stores these values in its database at the first start, so they must not change on upgrades.
Arguments: dict with ns, name (Secret) and key.
*/ -}}
{{- define "kc.keep" -}}
{{- $old := lookup "v1" "Secret" .ns .name -}}
{{- if and $old $old.data (hasKey $old.data .key) -}}
{{- index $old.data .key | b64dec -}}
{{- else -}}
{{- randAlphaNum 32 -}}
{{- end -}}
{{- end }}
