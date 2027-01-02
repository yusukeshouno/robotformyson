# Wi-Fi の見張り役

Mac mini に3分くらい届かず、ネットワークがおかしいとき、イモが自分で Wi-Fi をつなぎ直します。
声が変わった・呼んでも起きないときの原因の1つが、これでした（2027-01-02: Wi-Fi 機器が止まったあと、
Pi がちがう組の IP アドレスをもらい、Mac に届かなくなった）。

- つなぎ直すのは、Wi-Fi の番号がない・ルーターに届かない・前に Mac に届いていたときと番号の組がちがう、のどれかのときだけ。
  Mac の電源が切れているだけなら何もしません。
- つなぎ直しても だめなときは、5分・10分…と間をあけて（最長1時間）ためします。Wi-Fi の設定は変えません。

```bash
cd ~/robotformyson/deploy/wifi
sudo install -m 755 imo-wifi-watch.sh /usr/local/sbin/
sudo install -m 644 imo-wifi.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now imo-wifi

sudo imo-wifi-watch.sh --status      # いまのようす
journalctl -u imo-wifi               # つなぎ直した記録
sudo systemctl disable --now imo-wifi   # やめる
```

Mac の名前がちがうときは、`imo-wifi.service` の `MAC_HOST` を変えます。
