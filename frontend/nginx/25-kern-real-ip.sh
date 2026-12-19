#!/bin/sh
# Trusted reverse proxies (KERN_TRUSTED_PROXIES, space separated, e.g. "172.18.0.1" or "10.0.0.0/8").
# Kern limits sign-in attempts per address, so behind a proxy it must read the visitor's address from the
# proxy's X-Forwarded-For. nginx reads that header right to left and stops at the first address it does
# not trust, so a visitor cannot make one up. Empty: no proxy is trusted; whoever connects is the visitor.
set -eu
out=/etc/nginx/conf.d/00-kern-real-ip.conf
{
	echo "# Written by 25-kern-real-ip.sh at start-up from KERN_TRUSTED_PROXIES."
	echo "geo \$realip_remote_addr \$kern_trusted {"
	echo "	default 0;"
	for p in ${KERN_TRUSTED_PROXIES:-}; do
		case "$p" in *[!0-9a-fA-F.:/]*) echo "kern: ignoring trusted proxy '$p' (not an address)" >&2; continue ;; esac
		echo "	$p 1;"
	done
	echo "}"
	for p in ${KERN_TRUSTED_PROXIES:-}; do
		case "$p" in *[!0-9a-fA-F.:/]*) continue ;; esac
		echo "set_real_ip_from $p;"
	done
	echo "real_ip_header X-Forwarded-For;"
	echo "real_ip_recursive on;"
} > "$out"
