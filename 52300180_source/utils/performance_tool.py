"""
Performance tool for Metro MPLS test integration.

Muc tieu:
  - Tach logic thanh module de de goi tu he thong test.
  - Giu backward-compatibility voi cac ham cu.
  - Ho tro export ket qua ra JSON/CSV de pipeline CI doc.

Su dung nhanh trong Mininet CLI:
  mininet> py from utils.performance_tool import run_full_performance_test
  mininet> py run_full_performance_test(net)
"""

from __future__ import annotations

import csv
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Optional

try:
    from mininet.log import error as mn_error
    from mininet.log import info as mn_info
except Exception:
    # Fallback khi import ngoai Mininet (vi du unit test, CI).
    def mn_info(msg: str) -> None:
        print(msg, end="")

    def mn_error(msg: str) -> None:
        print(msg, end="")

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    HAS_MATPLOTLIB = True
except Exception:
    HAS_MATPLOTLIB = False


@dataclass(frozen=True)
class BranchConfig:
    label: str
    src: str
    dst: str
    dst_ip: str
    bw_mbps: int
    description: str = ""
    cross_dst_ip: Optional[str] = None
    cross_note: str = ""


@dataclass
class BranchMetrics:
    throughput_mbps: Optional[float]
    delay_ms: Optional[float]
    loss_pct: float
    jitter_ms: Optional[float]
    bw_limit_mbps: int
    src: str
    dst: str
    dst_ip: str
    cross_delay_ms: Optional[float] = None
    cross_loss_pct: Optional[float] = None
    cross_jitter_ms: Optional[float] = None


DEFAULT_BRANCHES = [
    BranchConfig(
        label="Branch 1 (Flat LAN)",
        src="PC1",
        dst="PC2",
        dst_ip="10.1.1.2",
        bw_mbps=300,
        description="Flat LAN / CE1-PE1",
    ),
    BranchConfig(
        label="Branch 2 (3-Tier)",
        src="A1H1",
        dst="A1H2",
        dst_ip="10.2.10.2",
        bw_mbps=600,
        description="3-Tier / CE2-PE2",
        cross_dst_ip="10.2.20.1",
        cross_note="Ping khac VLAN: VLAN10 -> VLAN20 (A1H1 -> A2H1)",
    ),
    BranchConfig(
        label="Branch 3 (Spine-Leaf)",
        src="LS1S1",
        dst="LS1S2",
        dst_ip="10.3.100.2",
        bw_mbps=1000,
        description="Spine-Leaf DC / CE3-PE3",
        cross_dst_ip="10.3.100.3",
        cross_note="Ping khac: LS1S1 -> LS2S1",
    ),
]

BRANCH_COLORS = ["#4C72B0", "#DD8452", "#55A868", "#C44E52", "#8172B3", "#64B5CD"]
BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = BASE_DIR / "image"


def _log(msg: str) -> None:
    mn_info(msg + "\n")


def _log_error(msg: str) -> None:
    mn_error(msg + "\n")


def _default_output_path(filename: str) -> str:
    return str(DEFAULT_OUTPUT_DIR / filename)


def _parse_ping(output: str) -> dict:
    result = {"avg_ms": None, "loss_pct": 0.0, "jitter_ms": None}

    m = re.search(r"(\d+(?:\.\d+)?)%\s+packet loss", output)
    if m:
        result["loss_pct"] = float(m.group(1))

    m = re.search(r"rtt min/avg/max/mdev\s*=\s*([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)", output)
    if m:
        result["avg_ms"] = float(m.group(2))
        result["jitter_ms"] = float(m.group(4))
        return result

    # BusyBox / mot so he dieu hanh dung "round-trip" format.
    m = re.search(
        r"round-trip min/avg/max(?:/stddev)?\s*=\s*([\d.]+)/([\d.]+)/([\d.]+)(?:/([\d.]+))?",
        output,
    )
    if m:
        result["avg_ms"] = float(m.group(2))
        if m.group(4):
            result["jitter_ms"] = float(m.group(4))

    return result


def _parse_iperf(output: str) -> Optional[float]:
    for line in reversed(output.splitlines()):
        m = re.search(r"([\d.]+)\s+([KMG])bits/sec", line)
        if not m:
            continue
        value = float(m.group(1))
        unit = m.group(2)
        if unit == "G":
            return value * 1000.0
        if unit == "M":
            return value
        return value / 1000.0
    return None


def _safe_get_node(net, node_name: str):
    try:
        return net.get(node_name)
    except Exception:
        return None


def _measure_ping(node_src, dst_ip: str, count: int) -> dict:
    output = node_src.cmd(f"ping -c {count} -i 0.1 {dst_ip} 2>&1")
    return _parse_ping(output)


def _measure_iperf(net, src_name: str, dst_name: str, dst_ip: str, duration: int) -> Optional[float]:
    dst = _safe_get_node(net, dst_name)
    src = _safe_get_node(net, src_name)
    if not dst or not src:
        return None

    # UDP first de do duoc muc su dung bang thong "raw", fallback TCP.
    dst.cmd('pkill -f "iperf -s" 2>/dev/null; sleep 0.2')
    dst.cmd("iperf -s -u -p 5201 &")
    time.sleep(0.4)
    # Mot so ban iperf khong chap nhan "-b 0" (bao inf secs), dung gioi han rat cao de mo phong unlimit.
    out = src.cmd(f"iperf -c {dst_ip} -u -b 1000M -t {duration} -p 5201 2>&1")
    dst.cmd('pkill -f "iperf -s" 2>/dev/null')
    tp = _parse_iperf(out)
    if tp is not None:
        return tp

    dst.cmd("iperf -s -p 5202 &")
    time.sleep(0.3)
    out = src.cmd(f"iperf -c {dst_ip} -t {duration} -p 5202 2>&1")
    dst.cmd('pkill -f "iperf -s" 2>/dev/null')
    return _parse_iperf(out)


def _format_metric(value: Optional[float], fmt: str, suffix: str = "") -> str:
    if value is None:
        return "N/A"
    return f"{format(value, fmt)}{suffix}"


def print_summary_table(results: Dict[str, BranchMetrics]) -> None:
    if not results:
        _log("[perf] Khong co ket qua de in.")
        return

    headers = ["Chi nhanh", "Throughput", "Delay", "Jitter", "Packet Loss"]
    widths = [24, 16, 12, 12, 14]

    _log("=" * 78)
    _log("BANG TONG HOP HIEU NANG")
    _log("=" * 78)
    _log("".join(h.ljust(w) for h, w in zip(headers, widths)))
    _log("-" * 78)

    for label, metric in results.items():
        row = [
            label[: widths[0] - 1],
            _format_metric(metric.throughput_mbps, ".1f", " Mbps"),
            _format_metric(metric.delay_ms, ".3f", " ms"),
            _format_metric(metric.jitter_ms, ".3f", " ms"),
            f"{metric.loss_pct:.1f}%",
        ]
        _log("".join(str(c).ljust(w) for c, w in zip(row, widths)))
    _log("=" * 78)


def measure_branch_performance(
    net,
    ping_count: int = 20,
    iperf_duration: int = 5,
    branches: Optional[list[BranchConfig]] = None,
    verbose: bool = True,
) -> Dict[str, BranchMetrics]:
    """
    Do hieu nang tung nhanh va tra ve ket qua co cau truc.
    Ham nay la API chinh de he thong test goi.
    """
    selected_branches = branches or DEFAULT_BRANCHES
    results: Dict[str, BranchMetrics] = {}

    if verbose:
        _log("")
        _log("=== BAT DAU DO HIEU NANG ===")
        _log(f"Ping count={ping_count} | iperf duration={iperf_duration}s")

    for cfg in selected_branches:
        if verbose:
            _log(f"[do] {cfg.label}: {cfg.src} -> {cfg.dst} ({cfg.dst_ip})")

        src = _safe_get_node(net, cfg.src)
        dst = _safe_get_node(net, cfg.dst)
        if not src or not dst:
            _log_error(f"[skip] Thieu node: src={cfg.src} hoac dst={cfg.dst}")
            continue

        ping_res = _measure_ping(src, cfg.dst_ip, ping_count)
        cross_ping_res = None
        if cfg.cross_dst_ip:
            cross_ping_res = _measure_ping(src, cfg.cross_dst_ip, ping_count)
        throughput = _measure_iperf(net, cfg.src, cfg.dst, cfg.dst_ip, iperf_duration)
        metric = BranchMetrics(
            throughput_mbps=throughput,
            delay_ms=ping_res["avg_ms"],
            loss_pct=ping_res["loss_pct"],
            jitter_ms=ping_res["jitter_ms"],
            bw_limit_mbps=cfg.bw_mbps,
            src=cfg.src,
            dst=cfg.dst,
            dst_ip=cfg.dst_ip,
            cross_delay_ms=cross_ping_res["avg_ms"] if cross_ping_res else None,
            cross_loss_pct=cross_ping_res["loss_pct"] if cross_ping_res else None,
            cross_jitter_ms=cross_ping_res["jitter_ms"] if cross_ping_res else None,
        )
        results[cfg.label] = metric

        if verbose:
            _log(
                "  -> Ping cung: Delay=%s | Jitter=%s | Loss=%.1f%% | TP=%s"
                % (
                    _format_metric(metric.delay_ms, ".3f", " ms"),
                    _format_metric(metric.jitter_ms, ".3f", " ms"),
                    metric.loss_pct,
                    _format_metric(metric.throughput_mbps, ".2f", " Mbps"),
                )
            )
            if cross_ping_res:
                _log(
                    "  -> %s: Delay=%s | Jitter=%s | Loss=%.1f%%"
                    % (
                        cfg.cross_note or cfg.cross_dst_ip,
                        _format_metric(metric.cross_delay_ms, ".3f", " ms"),
                        _format_metric(metric.cross_jitter_ms, ".3f", " ms"),
                        metric.cross_loss_pct or 0.0,
                    )
                )

    if verbose:
        print_summary_table(results)
    return results


def results_to_dict(results: Dict[str, BranchMetrics]) -> dict:
    return {label: asdict(metric) for label, metric in results.items()}


def save_results_json(results: Dict[str, BranchMetrics], output_path: str) -> str:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": int(time.time()),
        "results": results_to_dict(results),
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _log(f"[perf] Da luu JSON: {path}")
    return str(path)


def save_results_csv(results: Dict[str, BranchMetrics], output_path: str) -> str:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "branch_label",
                "src",
                "dst",
                "dst_ip",
                "bw_limit_mbps",
                "throughput_mbps",
                "delay_ms",
                "jitter_ms",
                "loss_pct",
            ]
        )
        for label, metric in results.items():
            writer.writerow(
                [
                    label,
                    metric.src,
                    metric.dst,
                    metric.dst_ip,
                    metric.bw_limit_mbps,
                    metric.throughput_mbps,
                    metric.delay_ms,
                    metric.jitter_ms,
                    metric.loss_pct,
                ]
            )
    _log(f"[perf] Da luu CSV: {path}")
    return str(path)


def plot_performance_comparison(
    results,
    output_path: str = _default_output_path("mpls_performance.png"),
    show: bool = False,
) -> Optional[str]:
    """
    Ve bieu do tong hop.
    Nhan vao ket qua dang dict cu hoac dict moi (BranchMetrics).
    """
    if not HAS_MATPLOTLIB:
        _log_error("[perf] Matplotlib chua co, bo qua ve bieu do.")
        return None
    if not results:
        _log_error("[perf] Khong co du lieu de ve.")
        return None

    normalized: Dict[str, BranchMetrics] = {}
    for label, value in results.items():
        if isinstance(value, BranchMetrics):
            normalized[label] = value
        else:
            normalized[label] = BranchMetrics(**value)

    labels = list(normalized.keys())
    throughputs = [(v.throughput_mbps or 0.0) for v in normalized.values()]
    delays = [(v.delay_ms or 0.0) for v in normalized.values()]
    jitters = [(v.jitter_ms or 0.0) for v in normalized.values()]
    losses = [v.loss_pct for v in normalized.values()]
    bw_limits = [v.bw_limit_mbps for v in normalized.values()]
    x = np.arange(len(labels))
    colors = BRANCH_COLORS[: len(labels)]

    fig, axes = plt.subplots(1, 3, figsize=(18, 5))
    fig.patch.set_facecolor("#F8F9FA")
    fig.suptitle("Metro MPLS Performance Comparison", fontsize=13, fontweight="bold")

    ax1, ax2, ax3 = axes
    ax1.bar(x, throughputs, color=colors, width=0.55)
    ax1.plot(x, bw_limits, "k--", linewidth=1.1, label="BW limit")
    ax1.set_title("Throughput")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, rotation=10, ha="right")
    ax1.set_ylabel("Mbps")
    ax1.legend(fontsize=8)
    ax1.grid(axis="y", alpha=0.3)

    ax2.bar(x, delays, yerr=jitters, capsize=5, color=colors, width=0.55)
    ax2.set_title("Delay (error bar = jitter)")
    ax2.set_xticks(x)
    ax2.set_xticklabels(labels, rotation=10, ha="right")
    ax2.set_ylabel("ms")
    ax2.grid(axis="y", alpha=0.3)

    ax3.plot(x, losses, marker="o", linewidth=2.0, color="#C44E52")
    ax3.set_title("Packet loss")
    ax3.set_xticks(x)
    ax3.set_xticklabels(labels, rotation=10, ha="right")
    ax3.set_ylabel("%")
    ax3.grid(axis="y", alpha=0.3)

    plt.tight_layout()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(str(out), dpi=140, bbox_inches="tight")
    if show:
        plt.show()
    plt.close(fig)
    _log(f"[perf] Da luu bieu do: {out}")
    return str(out)


def run_full_performance_test(
    net,
    ping_count: int = 20,
    iperf_duration: int = 5,
    output_path: str = _default_output_path("mpls_performance.png"),
    show_plot: bool = False,
    json_output: Optional[str] = _default_output_path("mpls_performance.json"),
    csv_output: Optional[str] = _default_output_path("mpls_performance.csv"),
    branches: Optional[list[BranchConfig]] = None,
) -> dict:
    """
    Pipeline full:
      1) Do hieu nang
      2) In bang tong hop
      3) Ve bieu do
      4) Export JSON/CSV cho he thong test

    Tra ve dict thuong de giu tuong thich API cu.
    """
    _log("*** [perf] Bat dau full performance test")
    metrics = measure_branch_performance(
        net=net,
        ping_count=ping_count,
        iperf_duration=iperf_duration,
        branches=branches,
        verbose=True,
    )

    plot_performance_comparison(metrics, output_path=output_path, show=show_plot)
    if json_output:
        save_results_json(metrics, json_output)
    if csv_output:
        save_results_csv(metrics, csv_output)

    _log("*** [perf] Hoan thanh full test.")
    return results_to_dict(metrics)


def demo_plot(output_path: str = _default_output_path("mpls_performance_demo.png")) -> None:
    """
    Ve demo bang du lieu gia, dung de test module nhanh.
    """
    fake_results = {
        "Branch 1 (Flat LAN)": BranchMetrics(
            throughput_mbps=247.3,
            delay_ms=1.234,
            loss_pct=0.0,
            jitter_ms=0.082,
            bw_limit_mbps=300,
            src="PC1",
            dst="PC2",
            dst_ip="10.1.1.2",
        ),
        "Branch 2 (3-Tier)": BranchMetrics(
            throughput_mbps=523.8,
            delay_ms=2.456,
            loss_pct=0.5,
            jitter_ms=0.215,
            bw_limit_mbps=600,
            src="A1H1",
            dst="A1H2",
            dst_ip="10.2.10.2",
        ),
        "Branch 3 (Spine-Leaf)": BranchMetrics(
            throughput_mbps=891.4,
            delay_ms=1.789,
            loss_pct=0.0,
            jitter_ms=0.134,
            bw_limit_mbps=1000,
            src="LS1S1",
            dst="LS1S2",
            dst_ip="10.3.100.2",
        ),
    }
    print_summary_table(fake_results)
    plot_performance_comparison(fake_results, output_path=output_path, show=False)
    save_results_json(fake_results, _default_output_path("mpls_performance_demo.json"))
    save_results_csv(fake_results, _default_output_path("mpls_performance_demo.csv"))


if __name__ == "__main__":
    demo_plot()
