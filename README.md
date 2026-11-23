# Mihomo 节点池

订阅地址：

```text
https://raw.githubusercontent.com/tzs0717b/mihomo-pool-crawler/main/clash-subscription.yaml
```

默认自动选择低延迟节点，每 5 分钟重新检测；局域网和国内流量直连，其余走「节点选择」。也可以手动指定节点。

标题格式：`🇸🇬 新加坡 · 554ms · 1.7MB/s`。延迟用 HTTPS 204 探测，全池测一次；排名靠前的节点再串行复测 3 次取中位数，避免并发探测虚高。这些节点同时经出口 IP 核验真实地区（Cloudflare trace 的 `loc`），标题用实测地区，未核验的仍沿用上游标记。带宽用 1 MiB 下载，剔除建连与首字节时间后算吞吐，只测复测通过的节点。未测的节点标题不标速度和实测地区。客户端后续自动测速不会改写标题。

目前手动更新，未启用 Actions。配置适用于 Mihomo/Clash Meta。

本地运行：

```sh
python -m pip install -r requirements.txt
python scripts/aggregate.py
python scripts/benchmark.py --mihomo /path/to/mihomo --speed-limit 50
/path/to/mihomo -t -d /tmp/mihomo-check -f clash-subscription.yaml
```

`benchmark.json` 记录测试时间、成功数和延迟范围。

## 采集源

- [Ruk1ng001/freeSub](https://github.com/Ruk1ng001/freeSub)
- [peasoft/NoMoreWalls](https://github.com/peasoft/NoMoreWalls)
- [chengaopan/AutoMergePublicNodes](https://github.com/chengaopan/AutoMergePublicNodes)
- [zhuhaiuk/free-nodes](https://github.com/zhuhaiuk/free-nodes)
- [free18/v2ray](https://github.com/free18/v2ray)
- [ermaozi/get_subscribe](https://github.com/ermaozi/get_subscribe)
- [mahdibland/ShadowsocksAggregator](https://github.com/mahdibland/ShadowsocksAggregator)
- [anaer/Sub](https://github.com/anaer/Sub)
- [yy1588133/proxy-pool](https://github.com/yy1588133/proxy-pool)
- [go4sharing/sub](https://github.com/go4sharing/sub)
- [wzmwayne/proxy-node](https://github.com/wzmwayne/proxy-node)
- [735754647/Free-Nodes](https://github.com/735754647/Free-Nodes)
- [steam-100/free-proxy-sub](https://github.com/steam-100/free-proxy-sub)
- [ermao 博客订阅](https://blog.ermao.net/sub/clash/ermao.net)
- [PuddinCat/BestClash](https://github.com/PuddinCat/BestClash)
- [snakem982/proxypool](https://github.com/snakem982/proxypool)
- [OgdenThomas/freesub](https://github.com/OgdenThomas/freesub)
- [clashfree.cc](https://clashfree.cc/)：固定 YAML 地址。
- [clashv2rayfree.com](https://clashv2rayfree.com/)：按北京时间抓取当天及前一天的 YAML，合并去重。
- [ovmvo/FreeSub](https://github.com/ovmvo/FreeSub)
- [Au1rxx/free-vpn-subscriptions](https://github.com/Au1rxx/free-vpn-subscriptions)
- [Barabama/FreeNodes](https://github.com/Barabama/FreeNodes)
- [ssrsub/ssr](https://github.com/ssrsub/ssr)
- [vxiaov/free_proxies](https://github.com/vxiaov/free_proxies)
- [xrayvip](https://www.xrayvip.com/free.yaml)
- [节点手册](https://jiedianshouce.com/free-nodes/)
- [firefoxmmx2/v2rayshare_subcription](https://github.com/firefoxmmx2/v2rayshare_subcription)
- [learnLi/free-nodes](https://github.com/learnLi/free-nodes)
- [kooker/FreeSubsCheck](https://github.com/kooker/FreeSubsCheck)
- [longyang1233/free-nodes-sub](https://github.com/longyang1233/free-nodes-sub)

`report.json` 记录每个源的抓取数量和去重后的新增数量。上游大多也是聚合池；地址能抓取不代表节点可用，可用性以本机测速为准。
