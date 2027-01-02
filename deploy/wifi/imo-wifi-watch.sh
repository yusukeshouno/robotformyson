#!/bin/bash
# Mac mini に届かなくなったとき、Wi-Fi をつなぎ直す見張り役（root で動かす。README.md 参照）。
#
# つなぎ直すのは「ネットワークがおかしい」ときだけ:
#   - Wi-Fi がつながっていない
#   - ルーターにも届かない
#   - 前に Mac に届いていたときと、番号（IP アドレス）の組がちがう
# Mac の電源が切れている・寝ているだけなら、何もしない。
MAC_HOST=${MAC_HOST:-Mac-mini.local}
MAC_PORTS=${MAC_PORTS:-"11434 8765 50021"}   # Ollama・Whisper・VOICEVOX のどれかに届けばよい
WIFI_DEV=${WIFI_DEV:-wlan0}
EVERY=${EVERY:-60}            # 見る間隔（秒）
FAILS=${FAILS:-3}             # 続けて何回おかしかったら、つなぎ直すか
WAIT_MIN=${WAIT_MIN:-300}     # つなぎ直しても だめなとき、つぎまで待つ秒数（2倍ずつ のばす）
WAIT_MAX=${WAIT_MAX:-3600}
UP_TRIES=${UP_TRIES:-10}
UP_PAUSE=${UP_PAUSE:-10}
STATE=${STATE:-/var/lib/imo-wifi}

say() { echo "[Wi-Fi] $*"; }

mac_ok() {
    local p
    for p in $MAC_PORTS; do
        timeout 4 bash -c 'exec 3<>"/dev/tcp/$0/$1"' "$MAC_HOST" "$p" 2>/dev/null && return 0
    done
    return 1
}

address() { ip -4 -o addr show dev "$WIFI_DEV" scope global 2>/dev/null | awk '{print $4; exit}'; }
net_of() { echo "${1%.*}"; }     # 192.168.1.23/24 → 192.168.1

router_ok() {
    local gw
    gw=$(ip -4 route show default dev "$WIFI_DEV" 2>/dev/null | awk '{print $3; exit}')
    [ -n "$gw" ] || return 1
    ping -c 2 -W 2 "$gw" >/dev/null 2>&1 && return 0
    # ping に答えないルーターもある。機器として見えていれば、届いていることにする
    ip neigh show "$gw" dev "$WIFI_DEV" 2>/dev/null | grep -q "lladdr.*\(REACHABLE\|DELAY\|STALE\)"
}

active_con() { nmcli -g GENERAL.CONNECTION device show "$WIFI_DEV" 2>/dev/null | head -1; }

# なぜおかしいか（おかしくなければ空）
trouble() {
    local addr good
    addr=$(address)
    [ -n "$addr" ] || { echo "Wi-Fi の番号がない"; return; }
    router_ok || { echo "ルーターに届かない（$addr）"; return; }
    good=$(cat "$STATE/net" 2>/dev/null)
    [ -z "$good" ] || [ "$(net_of "$addr")" = "$good" ] || echo "番号の組がちがう（$addr、前は $good.x）"
}

reconnect() {
    local con i
    con=$(active_con)
    [ -n "$con" ] && [ "$con" != "--" ] || con=$(cat "$STATE/con" 2>/dev/null)
    [ -n "$con" ] || { say "つなぐ先の名前が分からないので、何もしません"; return 1; }
    if [ -n "$(address)" ]; then      # もう切れているなら、つなぐだけ
        nmcli connection down "$con" >/dev/null 2>&1
        sleep "${DOWN_PAUSE:-5}"
    fi
    for ((i = 1; i <= UP_TRIES; i++)); do
        if nmcli connection up "$con" >/dev/null 2>&1; then
            say "つなぎ直しました（$(address)、$i 回め）"
            return 0
        fi
        sleep "$UP_PAUSE"
    done
    # 手で切ると自動接続が止まるので、もどしておく
    nmcli device set "$WIFI_DEV" autoconnect yes >/dev/null 2>&1
    say "つなぎ直せませんでした。あとでもう一度ためします"
    return 1
}

remember() {   # Mac に届いているときの番号の組と、Wi-Fi の名前をおぼえる（変わったときだけ書く）
    local net con
    net=$(net_of "$(address)"); con=$(active_con)
    [ -n "$net" ] && [ "$net" != "$(cat "$STATE/net" 2>/dev/null)" ] && echo "$net" >"$STATE/net"
    [ -n "$con" ] && [ "$con" != "--" ] && [ "$con" != "$(cat "$STATE/con" 2>/dev/null)" ] && echo "$con" >"$STATE/con"
    return 0
}

fails=0; wait=$WAIT_MIN; next=0
check() {
    local why
    if mac_ok; then
        [ "$next" = 0 ] || say "Mac mini に届くようになりました"
        remember; fails=0; wait=$WAIT_MIN; next=0
        return
    fi
    why=$(trouble)
    [ -n "$why" ] || { fails=0; return; }      # Mac が止まっているだけ
    fails=$((fails + 1))
    if [ "$fails" -ge "$FAILS" ] && [ "$SECONDS" -ge "$next" ]; then
        say "Mac mini に届きません: $why。つなぎ直します"
        fails=0
        if reconnect; then
            next=$((SECONDS + wait)); wait=$((wait * 2 > WAIT_MAX ? WAIT_MAX : wait * 2))
        else      # 電波がまだない: つながるまで、間をのばさずにためす
            next=$((SECONDS + 60))
        fi
    fi
}

mkdir -p "$STATE"
if [ "$1" = "--status" ]; then
    mac_ok && echo "Mac mini: 届く" || echo "Mac mini: 届かない"
    echo "番号: $(address) / おぼえている組: $(cat "$STATE/net" 2>/dev/null) / Wi-Fi: $(active_con)"
    echo "おかしな所: $(trouble)"
    exit 0
fi
say "見張りをはじめます（$MAC_HOST、$EVERY 秒ごと）"
for ((n = 0; ${ROUNDS:-0} == 0 || n < ROUNDS; n++)); do
    check
    sleep "$EVERY"
done
