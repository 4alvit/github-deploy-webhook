# Optional: manage tunnel ingress for the webhook hostname.
# Disabled by default — enabling replaces the tunnel's ingress list; merge
# carefully with existing hass / gateway / other hostnames before apply.
# GitHub webhooks should NOT require Access JWT (HMAC in the app is enough).

locals {
  manage_tunnel = var.manage_tunnel_config && var.tunnel_id != ""
}

resource "cloudflare_zero_trust_tunnel_cloudflared_config" "webhook" {
  count = local.manage_tunnel ? 1 : 0

  account_id = var.account_xyz
  tunnel_id  = var.tunnel_id

  config = {
    ingress = [
      {
        hostname = var.webhook_hostname
        path     = null
        service  = var.tunnel_origin_service
      },
      # REQUIRED catch-all — expand this list with every other public hostname
      # already on this tunnel before setting manage_tunnel_config=true.
      {
        service = "http_status:404"
      }
    ]
  }
}
