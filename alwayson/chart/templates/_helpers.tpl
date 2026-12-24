{{/* Not empty when the spots run on Claude, which needs the federation. */}}
{{- define "alwayson.claude" -}}
{{- if hasPrefix "claude-" .Values.durable.model }}true{{ end }}
{{- end }}
