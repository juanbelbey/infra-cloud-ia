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
