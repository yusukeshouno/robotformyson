"""Wi-Fi の見張り役のテスト。nmcli・ip・ping は にせものを使う（本物の Wi-Fi にはさわらない）。"""
import os
import shutil
import socket
import subprocess

import pytest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "deploy", "wifi", "imo-wifi-watch.sh")
pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="bash がない")

IP = """#!/bin/bash
case "$*" in
  *addr*) a=$(cat $T/addr); [ -n "$a" ] && echo "3: wlan0 inet $a brd x scope global wlan0";;
  *route*) [ -s $T/addr ] && echo "default via 10.0.0.1 dev wlan0";;
  *neigh*) cat $T/neigh 2>/dev/null;;
esac
true
"""
NMCLI = """#!/bin/bash
case "$*" in
  *device*) cat $T/con 2>/dev/null;;
  *down*) echo "$*" >> $T/calls;;
  *up*) echo "$*" >> $T/calls
        n=$(cat $T/upfail 2>/dev/null || echo 0)
        if [ "$n" -gt 0 ]; then echo $((n-1)) > $T/upfail; exit 1; fi
        cp $T/newaddr $T/addr 2>/dev/null;;
esac
true
"""
PING = "#!/bin/bash\n[ -e $T/router ]\n"


def run(tmp, rounds=4, mac=False, addr="192.168.150.9/24", router=True, good="192.168.150", con="home wifi", **files):
    (tmp / "bin").mkdir(exist_ok=True)
    for name, body in (("ip", IP), ("nmcli", NMCLI), ("ping", PING)):
        p = tmp / "bin" / name
        p.write_text(body)
        p.chmod(0o755)
    (tmp / "state").mkdir(exist_ok=True)
    (tmp / "addr").write_text(addr)
    (tmp / "con").write_text(con)
    if router:
        (tmp / "router").write_text("")
    if good:
        (tmp / "state" / "net").write_text(good)
    for k, v in files.items():
        (tmp / k).write_text(v)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    if mac:
        srv.listen(50)
    else:
        srv.close()
    env = dict(os.environ, T=str(tmp), PATH=f"{tmp / 'bin'}:{os.environ['PATH']}", STATE=str(tmp / "state"),
               MAC_HOST="127.0.0.1", MAC_PORTS=str(port), EVERY="0", DOWN_PAUSE="0", UP_PAUSE="0", ROUNDS=str(rounds))
    out = subprocess.run(["bash", SCRIPT], env=env, capture_output=True, text=True, timeout=30)
    srv.close()
    assert out.stderr == ""
    calls = tmp / "calls"
    return out.stdout, calls.read_text().splitlines() if calls.exists() else []


def test_mac_reachable_remembers_network(tmp_path):
    _, calls = run(tmp_path, mac=True, good="")
    assert calls == []
    assert (tmp_path / "state" / "net").read_text().strip() == "192.168.150"
    assert (tmp_path / "state" / "con").read_text().strip() == "home wifi"


def test_mac_asleep_does_nothing(tmp_path):
    assert run(tmp_path, rounds=8)[1] == []


def test_wrong_network_reconnects_once_then_waits(tmp_path):      # 2027-01-02 の故障
    out, calls = run(tmp_path, rounds=9, addr="192.168.11.3/24")
    assert calls == ["connection down home wifi", "connection up home wifi"]
    assert "番号の組がちがう" in out


def test_not_before_three_failures(tmp_path):
    assert run(tmp_path, rounds=2, addr="192.168.11.3/24")[1] == []


def test_router_gone_reconnects(tmp_path):
    out, calls = run(tmp_path, router=False, good="")
    assert len(calls) == 2 and "ルーターに届かない" in out


def test_router_that_ignores_ping_is_ok(tmp_path):
    assert run(tmp_path, router=False, neigh="10.0.0.1 lladdr aa:bb REACHABLE")[1] == []


def test_up_is_retried_and_uses_remembered_name(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "con").write_text("home wifi")
    out, calls = run(tmp_path, addr="", con="", upfail="2", newaddr="192.168.150.9/24")
    assert [c.split()[1] for c in calls] == ["up", "up", "up"]
    assert all(c.endswith("home wifi") for c in calls) and "3 回め" in out
