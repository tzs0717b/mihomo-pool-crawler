#!/usr/bin/env python3
"""Probe proxy nodes through Mihomo's local delay API and build a ready-to-use config."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "nodes.yaml"
DEFAULT_OUTPUT = ROOT / "clash-subscription.yaml"
DEFAULT_REPORT = ROOT / "benchmark.json"
TEST_URL = "https://www.gstatic.com/generate_204"
SPEED_BYTES = 4 * 1048576
SPEED_URL = f"https://speed.cloudflare.com/__down?bytes={SPEED_BYTES}"
SPEED_TEST_COUNT = 10
SPEED_TIMEOUT = 20
MIN_TRANSFER_SECONDS = 0.05
GEO_URL = "https://www.cloudflare.com/cdn-cgi/trace"
GEO_TIMEOUT = 8
RECHECK_TIMES = 3


def available_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def load_nodes(path: Path) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw = data.get("proxies", []) if isinstance(data, dict) else data
    if not isinstance(raw, list):
        raise ValueError("input must contain a proxies list")
    return [dict(item) for item in raw if isinstance(item, dict) and item.get("name")]


def with_unique_names(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result = []
    for index, source in enumerate(nodes):
        node = dict(source)
        base = str(node.get("name") or f"node-{index + 1}")[:100]
        name = base
        suffix = 2
        while name in seen:
            name = f"{base[:88]} #{suffix}"
            suffix += 1
        seen.add(name)
        node["name"] = name
        result.append(node)
    return result


def mihomo_config(nodes: list[dict[str, Any]], controller_port: int, proxy_port: int) -> dict[str, Any]:
    return {
        "mixed-port": proxy_port,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "error",
        "external-controller": f"127.0.0.1:{controller_port}",
        "proxies": nodes,
        "proxy-groups": [{"name": "GLOBAL", "type": "select", "proxies": ["DIRECT", *[node["name"] for node in nodes]]}],
        "rules": ["MATCH,GLOBAL"],
    }


def wait_api(base_url: str, process: subprocess.Popen[str], log_path: Path) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        if process.poll() is not None:
            details = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
            raise RuntimeError(f"Mihomo stopped during startup:\n{details}")
        try:
            with opener.open(f"{base_url}/version", timeout=1.5) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.25)
    details = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
    raise RuntimeError(f"Mihomo API did not start:\n{details}")


def probe(base_url: str, name: str, timeout_ms: int) -> tuple[str, int | None]:
    encoded_name = urllib.parse.quote(name, safe="")
    query = urllib.parse.urlencode({"url": TEST_URL, "timeout": str(timeout_ms)})
    request = urllib.request.Request(f"{base_url}/proxies/{encoded_name}/delay?{query}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=(timeout_ms / 1000) + 4) as response:
            payload = json.loads(response.read().decode("utf-8"))
        delay = payload.get("delay")
        if isinstance(delay, int) and 0 < delay <= timeout_ms:
            return name, delay
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        pass
    return name, None


COUNTRY_NAMES = {
    "🇨🇳": "中国", "🇭🇰": "香港", "🇲🇴": "澳门", "🇹🇼": "台湾", "🇯🇵": "日本",
    "🇰🇷": "韩国", "🇸🇬": "新加坡", "🇺🇸": "美国", "🇨🇦": "加拿大", "🇬🇧": "英国",
    "🇩🇪": "德国", "🇫🇷": "法国", "🇳🇱": "荷兰", "🇷🇺": "俄罗斯", "🇮🇳": "印度",
    "🇦🇺": "澳大利亚", "🇹🇭": "泰国", "🇻🇳": "越南", "🇲🇾": "马来西亚", "🇮🇩": "印度尼西亚",
    "🇹🇷": "土耳其", "🇮🇹": "意大利", "🇪🇸": "西班牙", "🇵🇱": "波兰", "🇨🇭": "瑞士",
    "🇸🇪": "瑞典", "🇳🇴": "挪威", "🇫🇮": "芬兰", "🇧🇪": "比利时", "🇦🇹": "奥地利",
    "🇧🇷": "巴西", "🇦🇪": "阿联酋", "🇮🇱": "以色列", "🇿🇦": "南非", "🇵🇭": "菲律宾",
}
CODE_NAMES = {
    "CN": "中国", "HK": "香港", "MO": "澳门", "TW": "台湾", "JP": "日本", "KR": "韩国",
    "SG": "新加坡", "US": "美国", "CA": "加拿大", "GB": "英国", "UK": "英国", "DE": "德国",
    "FR": "法国", "NL": "荷兰", "RU": "俄罗斯", "IN": "印度", "AU": "澳大利亚", "TH": "泰国",
    "VN": "越南", "MY": "马来西亚", "ID": "印度尼西亚", "TR": "土耳其", "IT": "意大利",
    "ES": "西班牙", "PL": "波兰", "CH": "瑞士", "SE": "瑞典", "NO": "挪威", "FI": "芬兰",
    "BE": "比利时", "AT": "奥地利", "BR": "巴西", "AE": "阿联酋", "IL": "以色列",
    "ZA": "南非", "PH": "菲律宾",
}


def country_flag(code: str) -> str:
    code = {"UK": "GB"}.get(code.upper(), code.upper())
    if len(code) != 2 or not code.isalpha():
        return "🌐"
    return "".join(chr(0x1F1E6 + ord(letter) - ord("A")) for letter in code)


def country_info(name: str) -> tuple[str, str]:
    for flag, country in COUNTRY_NAMES.items():
        if flag in name:
            return flag, country
    for code, country in CODE_NAMES.items():
        if re.search(rf"(?<![A-Za-z]){code}(?![A-Za-z])", name):
            return country_flag(code), country
    for country in CODE_NAMES.values():
        if country in name:
            code = next(code for code, label in CODE_NAMES.items() if label == country and code != "UK")
            return country_flag(code), country
    return "🌐", "未知地区"


def country_label(name: str) -> str:
    return country_info(name)[1]


def display_name(source_name: str, delay: int, speed_mbps: float | None = None, geo_code: str | None = None) -> str:
    if geo_code:
        flag, country = country_flag(geo_code), CODE_NAMES.get(geo_code.upper(), code_or_unknown(geo_code))
    else:
        flag, country = country_info(source_name)
    suffix = f" · {speed_mbps:.1f}MB/s" if speed_mbps is not None else ""
    return f"{flag} {country} · {delay}ms{suffix}"


def code_or_unknown(code: str) -> str:
    return CODE_NAMES.get(code.upper(), f"未知地区({code.upper()})")


def query_exit_geo(proxy_port: int, timeout: int = GEO_TIMEOUT) -> tuple[str | None, str | None]:
    """Return (country_code, exit_ip) as seen by Cloudflare through the proxy."""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": f"http://127.0.0.1:{proxy_port}", "https": f"http://127.0.0.1:{proxy_port}"})
    )
    request = urllib.request.Request(GEO_URL, headers={"User-Agent": "mihomo-pool-crawler/1.0"})
    try:
        with opener.open(request, timeout=timeout) as response:
            text = response.read(65536).decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None, None
    fields = dict(
        line.split("=", 1) for line in text.splitlines() if "=" in line
    )
    code = fields.get("loc", "").strip().upper()
    ip = fields.get("ip", "").strip()
    if len(code) == 2 and code.isalpha():
        return code, ip or None
    return None, ip or None


def measure_download_speed(proxy_port: int, timeout: int = SPEED_TIMEOUT) -> tuple[float | None, float | None]:
    """Return (throughput_MB_s, ttfb_seconds) using curl's own timing so buffering cannot distort it."""
    command = [
        "curl", "--silent", "--show-error", "--output", "/dev/null",
        "--proxy", f"http://127.0.0.1:{proxy_port}", "--noproxy", "",
        "--connect-timeout", "6", "--max-time", str(timeout),
        "--max-filesize", str(SPEED_BYTES),
        "--write-out", "%{http_code} %{size_download} %{time_starttransfer} %{time_total}",
        SPEED_URL,
    ]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=timeout + 5)
    except (subprocess.TimeoutExpired, OSError):
        return None, None
    parts = proc.stdout.strip().split()
    if proc.returncode != 0 or len(parts) != 4:
        return None, None
    try:
        code, size, ttfb, total = int(parts[0]), int(float(parts[1])), float(parts[2]), float(parts[3])
    except ValueError:
        return None, None
    if code != 200 or size < SPEED_BYTES // 4:
        return None, None
    transfer = total - ttfb
    if transfer <= 0 or transfer < MIN_TRANSFER_SECONDS:
        return None, ttfb
    return size / transfer / 1_000_000, ttfb

def api_request(base_url: str, path: str, method: str = "GET", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    body = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(f"{base_url}{path}", data=body, method=method, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=5) as response:
        return json.loads(response.read().decode("utf-8")) if response.status != 204 else {}


def select_proxy(base_url: str, name: str) -> None:
    api_request(base_url, "/proxies/GLOBAL", "PUT", {"name": name})


def stable_latency(
    base_url: str,
    node: dict[str, Any],
    timeout_ms: int,
    rounds: int = RECHECK_TIMES,
    min_successes: int | None = None,
) -> tuple[int | None, float]:
    """Return median successful latency and the fraction of successful rechecks."""
    required = min_successes if min_successes is not None else rounds
    samples: list[int] = []
    for _ in range(rounds):
        _, delay = probe(base_url, node["name"], timeout_ms)
        if delay is not None:
            samples.append(delay)
    if len(samples) < required:
        return None, len(samples) / rounds
    return sorted(samples)[len(samples) // 2], len(samples) / rounds


def verify_geo(base_url: str, node: dict[str, Any], proxy_port: int) -> tuple[str | None, str | None]:
    try:
        select_proxy(base_url, node["name"])
        time.sleep(0.15)
        return query_exit_geo(proxy_port)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None, None


def measure_candidates(
    base_url: str,
    nodes_with_latency: list[tuple[dict[str, Any], int]],
    proxy_port: int,
    limit: int = SPEED_TEST_COUNT,
) -> tuple[list[tuple[dict[str, Any], int]], dict[str, float], dict[str, dict[str, Any]]]:
    """Serially re-check the fastest `limit` nodes, verify exit region, and sample download speed."""
    ordered = sorted(nodes_with_latency, key=lambda row: (row[1], row[0]["name"].casefold()))
    candidates = ordered[:limit]
    speeds: dict[str, float] = {}
    details: dict[str, dict[str, Any]] = {}
    verified: list[tuple[dict[str, Any], int]] = []
    for index, (node, initial) in enumerate(candidates, 1):
        delay, success_rate = stable_latency(base_url, node, 4500, min_successes=2)
        if delay is None:
            print(f"stable {index}/{len(candidates)}: dropped ({success_rate:.0%} rechecks passed)", flush=True)
            details[node["name"]] = {"initial_ms": initial, "status": "unstable", "success_rate": success_rate}
            continue
        geo_code, exit_ip = verify_geo(base_url, node, proxy_port)
        try:
            select_proxy(base_url, node["name"])
            time.sleep(0.15)
            speed, overhead = measure_download_speed(proxy_port)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            speed, overhead = None, None
        verified.append((node, delay))
        details[node["name"]] = {
            "initial_ms": initial,
            "median_ms": delay,
            "success_rate": success_rate,
            "geo": geo_code,
            "exit_ip": exit_ip,
            "speed_MB_s": round(speed, 3) if speed is not None else None,
            "setup_seconds": round(overhead, 3) if overhead is not None else None,
        }
        if speed is not None:
            speeds[node["name"]] = speed
        print(
            f"stable {index}/{len(candidates)}: {delay}ms geo={geo_code or '-'} "
            f"success={success_rate:.0%} speed={speed:.2f}MB/s" if speed is not None else
            f"stable {index}/{len(candidates)}: {delay}ms geo={geo_code or '-'} success={success_rate:.0%} speed=-",
            flush=True,
        )
    return verified, speeds, details


def rank_nodes(
    nodes_with_latency: list[tuple[dict[str, Any], int]],
    speeds: dict[str, float] | None = None,
    stability: dict[str, float] | None = None,
) -> list[tuple[dict[str, Any], int]]:
    speeds = speeds or {}
    stability = stability or {}
    return sorted(
        nodes_with_latency,
        key=lambda row: (
            -stability.get(row[0]["name"], 0.0),
            row[1],
            -speeds.get(row[0]["name"], 0.0),
            row[0]["name"].casefold(),
        ),
    )


def config_for_output(
    nodes_with_latency: list[tuple[dict[str, Any], int]],
    speeds: dict[str, float] | None = None,
    geo: dict[str, str] | None = None,
    stability: dict[str, float] | None = None,
    unmeasured_nodes: list[dict[str, Any]] | None = None,
    unmeasured_delays: dict[str, int] | None = None,
) -> dict[str, Any]:
    speeds = speeds or {}
    geo = geo or {}
    stability = stability or {}
    unmeasured_nodes = unmeasured_nodes or []
    unmeasured_delays = unmeasured_delays or {}
    ranked = rank_nodes(nodes_with_latency, speeds, stability)
    proxies: list[dict[str, Any]] = []
    used_names: set[str] = set()

    def append_node(source: dict[str, Any], title: str) -> str:
        node = dict(source)
        base = title
        name = base
        suffix = 2
        while name in used_names:
            name = f"{base} #{suffix}"
            suffix += 1
        used_names.add(name)
        node["name"] = name
        proxies.append(node)
        return name

    ranked_names = [
        append_node(
            source,
            display_name(str(source.get("name", "")), delay, speeds.get(source["name"]), geo.get(source["name"]))
            + (f" · 稳定{stability[source['name']] * 100:.0f}%" if source["name"] in stability else ""),
        )
        for source, delay in ranked
    ]
    unmeasured_names = [
        append_node(
            node,
            f"{display_name(str(node.get('name', '')), unmeasured_delays[node['name']])} · 未复测"
            if node.get("name") in unmeasured_delays
            else f"未复测 · {node['name']}",
        )
        for node in unmeasured_nodes
    ]
    return {
        "mixed-port": 7890,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "ipv6": False,
        "proxies": proxies,
        "proxy-groups": [
            {"name": "质量排序", "type": "select", "proxies": ranked_names or ["DIRECT"]},
            {"name": "自动测速", "type": "url-test", "proxies": ranked_names or ["DIRECT"], "url": TEST_URL, "interval": 300, "tolerance": 80},
            {"name": "未复测", "type": "select", "proxies": unmeasured_names or ["DIRECT"]},
            {"name": "节点选择", "type": "select", "proxies": ["质量排序", "自动测速", "DIRECT", "未复测"]},
        ],
        "rules": [
            "GEOSITE,private,DIRECT",
            "GEOSITE,cn,DIRECT",
            "GEOIP,LAN,DIRECT,no-resolve",
            "GEOIP,CN,DIRECT,no-resolve",
            "MATCH,节点选择",
        ],
    }


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def run(input_path: Path, output_path: Path, report_path: Path, mihomo: str, workers: int, timeout_ms: int, speed_limit: int = SPEED_TEST_COUNT) -> int:
    nodes = with_unique_names(load_nodes(input_path))
    if not nodes:
        raise ValueError("no proxy nodes found")

    controller_port = available_port()
    proxy_port = available_port()
    base_url = f"http://127.0.0.1:{controller_port}"
    with tempfile.TemporaryDirectory(prefix="mihomo-benchmark-") as temporary:
        tempdir = Path(temporary)
        config_path = tempdir / "bench.yaml"
        data_dir = tempdir / "data"
        log_path = tempdir / "mihomo.log"
        config_path.write_text(
            yaml.safe_dump(mihomo_config(nodes, controller_port, proxy_port), allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        command = [mihomo, "-d", str(data_dir), "-f", str(config_path)]
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, text=True)
        try:
            wait_api(base_url, process, log_path)
            success: list[tuple[dict[str, Any], int]] = []
            failures = 0
            lock = threading.Lock()
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {executor.submit(probe, base_url, node["name"], timeout_ms): node for node in nodes}
                for future in concurrent.futures.as_completed(futures):
                    name, delay = future.result()
                    node = futures[future]
                    if delay is None:
                        failures += 1
                    else:
                        success.append((node, delay))
                    with lock:
                        done = len(success) + failures
                        if done % 100 == 0 or done == len(nodes):
                            print(f"probed {done}/{len(nodes)}; alive {len(success)}", flush=True)
            success.sort(key=lambda row: (row[1], row[0]["name"].casefold()))
            if not success:
                print("No nodes passed the latency test; previous output kept.", file=sys.stderr)
                return 1
            tested, speeds, details = measure_candidates(base_url, success, proxy_port, speed_limit)
            if not tested:
                print("No node survived the stability re-check; previous output kept.", file=sys.stderr)
                return 1
            stability = {
                node["name"]: float(details[node["name"]].get("success_rate", 1.0))
                for node, _ in tested
            }
            deep_names = {node["name"] for node, _ in tested}
            unmeasured_rows = [(node, delay) for node, delay in success if node["name"] not in deep_names]
            unmeasured = [node for node, _ in unmeasured_rows]
            unmeasured_delays = {node["name"]: delay for node, delay in unmeasured_rows}
            geo = {name: info["geo"] for name, info in details.items() if info.get("geo")}
            config = config_for_output(tested, speeds, geo, stability, unmeasured, unmeasured_delays)
            content = yaml.safe_dump(config, allow_unicode=True, sort_keys=False, width=120)
            atomic_write(output_path, content)
            delays = [delay for _, delay in success]
            ranked_delays = [delay for _, delay in rank_nodes(tested, speeds, stability)]
            ranked_results = rank_nodes(tested, speeds, stability)
            mismatched = [
                {
                    "upstream": country_label(str(next(n for n, _ in success if n["name"] == name)["name"])),
                    "verified": code_or_unknown(info["geo"]),
                }
                for name, info in details.items()
                if info.get("geo") and country_label(str(next(n for n, _ in success if n["name"] == name)["name"])) != code_or_unknown(info["geo"])
            ]
            report = {
                "tested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "test_url": TEST_URL,
                "tested": len(nodes),
                "alive": len(success),
                "failed": failures,
                "timeout_ms": timeout_ms,
                "stability": {
                    "rechecks": RECHECK_TIMES,
                    "minimum_successes": 2,
                    "candidates": min(speed_limit, len(success)),
                    "survived": len(tested),
                    "success_rates": {
                        display_name(node["name"], delay, speeds.get(node["name"]), geo.get(node["name"])): stability[node["name"]]
                        for node, delay in tested
                    },
                },
                "geo": {
                    "url": GEO_URL,
                    "verified": len(geo),
                    "upstream_mismatched": len(mismatched),
                    "examples": mismatched[:20],
                },
                "speed_test": {
                    "url": SPEED_URL,
                    "sample_bytes": SPEED_BYTES,
                    "candidates": min(speed_limit, len(success)),
                    "sampling": f"fastest {speed_limit} by median latency; stability-ranked output",
                    "throughput_excludes_setup": True,
                    "measured": len(speeds),
                    "results_MB_s": {
                        display_name(node["name"], delay, speeds.get(node["name"]), geo.get(node["name"])): round(speeds[node["name"]], 2)
                        for node, delay in ranked_results
                        if node["name"] in speeds
                    },
                },
                "latency_ms": {
                    "min": min(delays),
                    "median": sorted(delays)[len(delays) // 2],
                    "max": max(delays),
                    "ranked_candidates": [
                        {"rank": rank, "latency_ms": delay}
                        for rank, delay in enumerate(ranked_delays, 1)
                    ],
                },
            }
            atomic_write(report_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
            print(f"Wrote {len(tested) + len(unmeasured)} passing nodes ({len(tested)} stable-ranked, {len(unmeasured)} latency-only, {len(speeds)} speed-tested) to {output_path}")
            return 0
        finally:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--mihomo", default=os.environ.get("MIHOMO_BIN", "mihomo"))
    parser.add_argument("--workers", type=int, default=32)
    parser.add_argument("--timeout-ms", type=int, default=4500)
    parser.add_argument("--speed-limit", type=int, default=SPEED_TEST_COUNT, help="how many fastest nodes get re-checked and speed sampled")
    args = parser.parse_args()
    if not 1 <= args.workers <= 128:
        parser.error("--workers must be between 1 and 128")
    if not 1 <= args.speed_limit <= 2000:
        parser.error("--speed-limit must be between 1 and 2000")
    if not 500 <= args.timeout_ms <= 30000:
        parser.error("--timeout-ms must be between 500 and 30000")
    try:
        return run(args.input.resolve(), args.output.resolve(), args.report.resolve(), args.mihomo, args.workers, args.timeout_ms, args.speed_limit)
    except (OSError, ValueError, RuntimeError, yaml.YAMLError) as exc:
        print(f"benchmark failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
