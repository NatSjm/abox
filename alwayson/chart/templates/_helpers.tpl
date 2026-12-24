{{/* Flags shared by the pod and the AX Task. */}}
{{- define "alwayson.commonArgs" -}}
- --mcp-server=k8s=cmd:kubernetes-mcp-server --config /etc/alwayson/k8s-mcp.toml
- --mcp-allow-tools=k8s={{ .Values.allowTools.k8s }}
- --mcp-server=gh=cmd:github-mcp-server stdio --read-only
- --mcp-allow-tools=gh={{ .Values.allowTools.gh }}
- --xray-map={{ .Values.xrayMap }}
- --chat-model={{ .Values.chatModel }}
- --reflection={{ .Values.reflection }}
{{- end }}
