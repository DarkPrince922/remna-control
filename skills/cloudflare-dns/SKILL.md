---
name: cloudflare-dns
description: Inspect Cloudflare zones and DNS records and safely prepare DNS records for Remna Control infrastructure.
---

# Cloudflare DNS

Use the Cloudflare MCP tools for DNS. The API token is stored encrypted by Remna Control and is never returned to the agent.

## Available tools

- `cloudflare_list_zones`: list zones available to the saved token.
- `cloudflare_list_dns_records`: read records in a zone, optionally by exact name.
- `cloudflare_upsert_a_record`: create or update a DNS-only A record (`proxied=false`) under the selected work mode. Existing records require approval. Preserve other record types and stop on duplicate A records.

## Workflow

1. List zones and match the requested domain to the exact zone. If the domain or target server IP is ambiguous, ask which to use.
2. Read existing records for the exact hostname. Preserve unrelated records. If a CNAME or another record type conflicts, stop and explain it; do not delete or replace it.
3. Before changing DNS, state the full hostname, IPv4 address, zone, TTL, and DNS-only setting. Submit one `cloudflare_upsert_a_record` call when the mode allows changes. Wait if the panel requests approval.
4. After the tool succeeds, read the record again and report the resulting content and proxy state.

## Certificate and self-steal setup

- An A record only points a hostname to an IPv4 address. For an end-to-end self-steal task, do not stop after DNS: continue with the SSH skill to build the page on the selected node and request a Let's Encrypt certificate using HTTP-01 when supported.
- HTTP-01 needs the origin to serve `/.well-known/acme-challenge/` on inbound port 80. Verify DNS and challenge reachability before claiming issuance. If the server's firewall or provider blocks port 80, report the blocker; do not switch to DNS-01 because TXT mutation is not available.
- A DNS-01 flow needs a temporary `_acme-challenge` TXT record. There is no TXT mutation tool yet. Do not pretend the A-record tool can perform DNS-01 or ask the user to expose the Cloudflare token in an SSH command.
- Never change Cloudflare zone-wide SSL/TLS settings or proxy settings through guessed API calls. The A-record tool deliberately creates DNS-only records for direct origin/certificate setup.
- Do not claim that a certificate was issued or installed until the server-side ACME command reports success and the resulting certificate is verified.
- The user requires that Chrome fingerprint not be used. Keep that requirement when coordinating with the SSH/self-steal runbook.
