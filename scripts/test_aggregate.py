import unittest

from datetime import datetime, timezone
from aggregate import canonical, clean_control_characters, is_valid_proxy, parse_document, default_sources
from benchmark import (
    MIN_TRANSFER_SECONDS,
    SPEED_BYTES,
    country_info,
    display_name,
    config_for_output,
    measure_download_speed,
    rank_nodes,
    stable_latency,
)


class AggregateTests(unittest.TestCase):
    def test_dated_sources_use_beijing_day(self):
        sources = default_sources(datetime(2026, 11, 21, 17, tzinfo=timezone.utc))
        self.assertIn("clashv2rayfree-20261122", sources)
        self.assertIn("clashv2rayfree-20261121", sources)
        self.assertNotIn("clashv2rayfree-20261120", sources)

    def test_country_flags_and_display_name(self):
        self.assertEqual(country_info("🇯🇵 Japan"), ("🇯🇵", "日本"))
        self.assertEqual(country_info("HK - zhuhai.uk"), ("🇭🇰", "香港"))
        self.assertEqual(display_name("🇩🇪 Germany", 410, 2.35), "🇩🇪 德国 · 410ms · 2.4MB/s")
        self.assertIn("🌐 未知地区", display_name("no region", 800))

    def test_output_group_contains_named_nodes(self):
        config = config_for_output([({"name": "JP node", "type": "ss", "server": "example.org", "port": 443}, 250)], {"JP node": 1.5})
        self.assertEqual(config["proxies"][0]["name"], "🇯🇵 日本 · 250ms · 1.5MB/s")
        self.assertEqual(config["proxy-groups"][0]["name"], "质量排序")
        self.assertEqual(config["proxy-groups"][1]["type"], "url-test")
        self.assertEqual(config["rules"][-1], "MATCH,节点选择")

    def test_quality_sort_prefers_stability_then_latency_then_speed(self):
        stable = {"name": "stable", "type": "ss", "server": "stable.example", "port": 443}
        fast = {"name": "fast", "type": "ss", "server": "fast.example", "port": 443}
        slow = {"name": "slow", "type": "ss", "server": "slow.example", "port": 443}
        ordered = rank_nodes([(fast, 100), (slow, 90), (stable, 140)], {"fast": 4.0, "slow": 1.0}, {"stable": 1.0, "fast": 2 / 3, "slow": 2 / 3})
        self.assertEqual([node["name"] for node, _ in ordered], ["stable", "slow", "fast"])

    def test_unmeasured_node_titles_show_initial_latency(self):
        node = {"name": "🇯🇵 Japan node", "type": "ss", "server": "japan.example", "port": 443}
        config = config_for_output([], unmeasured_nodes=[node], unmeasured_delays={node["name"]: 312})
        self.assertEqual(config["proxies"][0]["name"], "🇯🇵 日本 · 312ms · 未复测")
        self.assertEqual(config["proxy-groups"][2]["proxies"], ["🇯🇵 日本 · 312ms · 未复测"])

    def test_speed_sample_handles_fast_transfers(self):
        self.assertEqual(SPEED_BYTES, 4 * 1024 * 1024)
        self.assertEqual(MIN_TRANSFER_SECONDS, 0.05)

        class Result:
            returncode = 0
            stdout = "200 4194304 0.03 0.08"

        from unittest.mock import patch
        with patch("benchmark.subprocess.run", return_value=Result()):
            speed, overhead = measure_download_speed(12345)
        self.assertIsNotNone(speed)
        self.assertAlmostEqual(speed, SPEED_BYTES / 1_000_000 / 0.05)
        self.assertEqual(overhead, 0.03)

    def test_failed_rechecks_are_excluded_but_ranked_for_stability(self):
        good = {"name": "good", "type": "ss", "server": "good.example", "port": 443}
        partial = {"name": "partial", "type": "ss", "server": "partial.example", "port": 443}
        untested = {"name": "untested", "type": "ss", "server": "untested.example", "port": 443}
        config = config_for_output([(partial, 100), (good, 120)], {"partial": 8.0, "good": 2.0}, stability={"partial": 2 / 3, "good": 1.0}, unmeasured_nodes=[untested])
        self.assertEqual(config["proxies"][0]["name"], "🌐 未知地区 · 120ms · 2.0MB/s · 稳定100%")
        self.assertEqual([node["name"] for node in config["proxies"]], ["🌐 未知地区 · 120ms · 2.0MB/s · 稳定100%", "🌐 未知地区 · 100ms · 8.0MB/s · 稳定67%", "未复测 · untested"])
        self.assertEqual(config["proxy-groups"][0]["name"], "质量排序")
        self.assertEqual(config["proxy-groups"][0]["proxies"], [config["proxies"][0]["name"], config["proxies"][1]["name"]])
        self.assertEqual(config["proxy-groups"][2]["proxies"], ["未复测 · untested"])

    def test_parses_proxy_list(self):
        result = parse_document("proxies:\n  - {name: test, type: socks5, server: 1.2.3.4, port: 1080}\n")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["server"], "1.2.3.4")

    def test_recursive_control_character_cleanup_preserves_flags(self):
        source = {
            "name": "🇭🇰 Hong Kong\u009f",
            "sni": "https://t.me/name\u0080\u009f",
            "alpn": ["h2\u0080", "h3"],
            "nested": {"key\u0085": "value\u009c"},
            "number": 7,
        }
        cleaned = clean_control_characters(source)
        self.assertEqual(cleaned["name"], "🇭🇰 Hong Kong")
        self.assertEqual(cleaned["sni"], "https://t.me/name")
        self.assertEqual(cleaned["alpn"], ["h2", "h3"])
        self.assertEqual(cleaned["nested"], {"key": "value"})
        self.assertEqual(cleaned["number"], 7)

    def test_rejects_loopback_and_bad_ports(self):
        template = {"name": "x", "type": "ss", "server": "127.0.0.53", "port": 443}
        self.assertFalse(is_valid_proxy(template))
        template.update(server="example.org", port=70000)
        self.assertFalse(is_valid_proxy(template))

    def test_accepts_supported_proxy(self):
        self.assertTrue(is_valid_proxy({"name": "x", "type": "vless", "server": "node.example", "port": 443}))

    def test_dedupe_ignores_name(self):
        first = {"name": "first", "type": "ss", "server": "node.example", "port": 443}
        second = {**first, "name": "second"}
        self.assertEqual(canonical(first), canonical(second))


if __name__ == "__main__":
    unittest.main()
