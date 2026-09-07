# CNAME webhook hostname → Cloudflare Tunnel
resource "cloudflare_dns_record" "webhook" {
  zone_id = var.zone_id
  name    = var.webhook_hostname
  type    = "CNAME"
  content = var.tunnel_cname_target
  proxied = true
  ttl     = 1
  comment = "github-deploy-webhook deploy ingress"
}
