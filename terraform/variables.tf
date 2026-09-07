variable "account_xyz" {
  description = "Cloudflare Account ID"
  type        = string
}

variable "email_xyz" {
  description = "Cloudflare account email"
  type        = string
}

variable "key_xyz" {
  description = "Cloudflare Global API Key"
  type        = string
  sensitive   = true
}

variable "zone_id" {
  description = "Cloudflare zone ID for the webhook hostname"
  type        = string
}

variable "webhook_hostname" {
  description = "Public hostname for the deploy webhook (e.g. deploy.example.com)"
  type        = string
}

variable "tunnel_cname_target" {
  description = "Tunnel DNS target (e.g. <tunnel-id>.cfargotunnel.com)"
  type        = string
}

variable "team_name" {
  description = "Zero Trust team name (unused unless Access is enabled later)"
  type        = string
  default     = ""
}

variable "manage_tunnel_config" {
  description = "If true, manage tunnel ingress for webhook_hostname. Dangerous on a shared tunnel — expand ingress list to include every other hostname first."
  type        = bool
  default     = false
}

variable "tunnel_id" {
  description = "Cloudflare Tunnel ID (required when manage_tunnel_config=true)"
  type        = string
  default     = ""
}

variable "tunnel_origin_service" {
  description = "Origin URL cloudflared reaches for the webhook (host or docker network)"
  type        = string
  default     = "http://127.0.0.1:9001"
}
