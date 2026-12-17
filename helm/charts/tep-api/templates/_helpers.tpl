{{/*
Nombre completo. Si el nombre de release ya contiene el del chart
("helm install tep-api ..."), se usa tal cual para evitar "tep-api-tep-api".
*/}}
{{- define "tep-api.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{/*
Conexión a Postgres (variables estándar PG*), compartida por la API y el Job
de reentrenamiento. La clave sale del Secret del chart postgres.
*/}}
{{- define "tep-api.pgEnv" -}}
- name: PGHOST
  value: {{ .Values.postgres.host | quote }}
- name: PGPORT
  value: {{ .Values.postgres.port | quote }}
- name: PGDATABASE
  valueFrom:
    secretKeyRef:
      name: {{ .Values.postgres.secretName }}
      key: POSTGRES_DB
- name: PGUSER
  valueFrom:
    secretKeyRef:
      name: {{ .Values.postgres.secretName }}
      key: POSTGRES_USER
- name: PGPASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ .Values.postgres.secretName }}
      key: POSTGRES_PASSWORD
{{- end -}}
