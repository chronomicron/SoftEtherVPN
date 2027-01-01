# Test fixtures

The `vpncmd/` files are minimal excerpts of actual SoftEther VPN Client output pasted by the user during GUI testing. They retain the command and table/status text needed by parser tests and omit timestamps, local paths, session identifiers, and adapter MAC addresses.

The `vpngate/servers_table_excerpt.html` file is a 2026-12-20 capture excerpt from the official [VPN Gate server page](https://www.vpngate.net/en/). It retains the first five cells of one Japanese relay row, including the reported IPv4 address and SSL-VPN TCP port. Dynamic links and later columns are omitted; the markup inside the retained cells is from the captured page.

The `nftables/softether_sentry_schema_v1.json` and
`nftables/softether_sentry_schema_v2.json` files are representative synthetic
fixtures for `nft --json list table`. They exercise output with and without
volatile handle fields and with different version metadata. They are not
captures from target distributions. The tests verify structural compatibility
with both shapes, the expected drop-chain layout, and root-UID relay matches.
Actual Mint and Debian output should be added when those supported targets are
available for live validation.
