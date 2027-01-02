#!/bin/sh
# Closes the way into the local network, and goes on as user 1000.
#
# Whoever steers this browser could otherwise open what is only meant for people at home: the router, and AI Studio itself, where the page of the
# notebook shows what is kept from models. BROWSER_LOCAL_ADDRESSES has the exceptions, or "all".
set -eu
allowed=$(echo "${BROWSER_LOCAL_ADDRESSES:-}" | tr ',' ' ')
if [ "$allowed" = all ]; then
    echo "BROWSER_LOCAL_ADDRESSES=all: this browser, and a model in it, can reach the local network and AI Studio"
else
    open=""
    for address in $allowed; do
        case $address in
            *:*) open="$open ip6 daddr $address accept;" ;;
            *) open="$open ip daddr $address accept;" ;;
        esac
    done
    # Docker's own name server is at 127.0.0.11, so it stays within reach.
    if ! nft -f - <<RULES
add table inet ai_studio
flush table inet ai_studio
table inet ai_studio {
    chain output {
        type filter hook output priority 0; policy accept;
        oifname "lo" accept;
        meta l4proto ipv6-icmp accept;
        $open
        ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16, 198.18.0.0/15, 224.0.0.0/3 } reject;
        ip6 daddr { ::ffff:0:0/96, 64:ff9b::/96, fc00::/7, fe80::/10, ff00::/8 } reject;
    }
}
RULES
    then
        echo "The browser doesn't start, because the local network can't be closed to it. Is BROWSER_LOCAL_ADDRESSES in .env a list of addresses, such as 192.168.1.20?"
        echo "If it is, this system may have no nftables. BROWSER_LOCAL_ADDRESSES=all starts the browser without this protection"
        sleep 20
        exit 1
    fi
fi
# From here on, nobody in this container can change that again.
exec setpriv --reuid=1000 --regid=1000 --clear-groups --no-new-privs \
    selkies session --runtime-dir=/run/user/1000 --unix-socket=/run/browser/stream.sock \
        --session="sleep infinity" --wayland-session="sleep infinity"
