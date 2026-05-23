"""
Performance tool for Metro MPLS – Inter-Branch measurement.

Vẽ biểu đồ băng thông, độ trễ, rớt gói cho 3 cặp liên chi nhánh:
  br1-1 : Branch 1 <-> Branch 1 (nội bộ / baseline)
  br1-2 : Branch 1 <-> Branch 2
  br1-3 : Branch 1 <-> Branch 3
"""

from __future__ import annotations

import csv
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional

import sys, io
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
else:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

try:
    from mininet.log import error as mn_error
    from mininet.log import info as mn_info
except Exception:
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


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InterBranchConfig:
    label: str        # "br1-1" | "br1-2" | "br1-3"
    src: str          # tên node nguồn trong Mininet
    dst: str          # tên node đích
    dst_ip: str       # IP đích để ping / iperf
    bw_limit_mbps: int


@dataclass
class InterBranchMetrics:
    label: str
    src: str
    dst: str
    dst_ip: str
    bw_limit_mbps: int
    throughput_mbps: Optional[float]
    delay_ms: Optional[float]
    jitter_ms: Optional[float]
    loss_pct: float


# ---------------------------------------------------------------------------
# Default cấu hình 3 cặp liên chi nhánh
# ---------------------------------------------------------------------------

DEFAULT_INTER_BRANCHES: List[InterBranchConfig] = [
    InterBranchConfig(
        label="br1-1",
        src="PC1",
        dst="PC2",
        dst_ip="10.1.1.2",
        bw_limit_mbps=300,
    ),
    InterBranchConfig(
        label="br1-2",
        src="PC1",
        dst="A1H1",
        dst_ip="10.2.10.1",
        bw_limit_mbps=300,
    ),
    InterBranchConfig(
        label="br1-3",
        src="PC1",
        dst="LS1S1",
        dst_ip="10.3.100.1",
        bw_limit_mbps=300,
    ),
]

# Màu cho mỗi cột
BAR_COLORS = ["#4C72B0", "#DD8452", "#55A868"]

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = BASE_DIR / "image"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _log(msg: str) -> None:
    mn_info(msg + "\n")

def _log_error(msg: str) -> None:
    mn_error(msg + "\n")

def _default_out(filename: str) -> str:
    return str(DEFAULT_OUTPUT_DIR / filename)

def _fmt(value: Optional[float], fmt: str, suffix: str = "") -> str:
    return "N/A" if value is None else f"{format(value, fmt)}{suffix}"


def _parse_ping(output: str) -> dict:
    result = {"avg_ms": None, "loss_pct": 0.0, "jitter_ms": None}
    m = re.search(r"(\d+(?:\.\d+)?)\%\s+packet loss", output)
    if m:
        result["loss_pct"] = float(m.group(1))
    m = re.search(r"rtt min/avg/max/mdev\s*=\s*([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)", output)
    if m:
        result["avg_ms"] = float(m.group(2))
        result["jitter_ms"] = float(m.group(4))
        return result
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
        v, u = float(m.group(1)), m.group(2)
        if u == "G":
            return v * 1000.0
        if u == "M":
            return v
        return v / 1000.0
    return None


def _safe_node(net, name: str):
    try:
        return net.get(name)
    except Exception:
        return None


def _ping(src_node, dst_ip: str, count: int) -> dict:
    out = src_node.cmd(f"ping -c {count} -i 0.1 {dst_ip} 2>&1")
    return _parse_ping(out)


def _iperf(net, src_name: str, dst_name: str, dst_ip: str, duration: int) -> Optional[float]:
    src = _safe_node(net, src_name)
    dst = _safe_node(net, dst_name)
    if not src or not dst:
        return None
    dst.cmd('pkill -f "iperf -s" 2>/dev/null; sleep 0.2')
    dst.cmd("iperf -s -u -p 5201 &")
    time.sleep(0.4)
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


# ---------------------------------------------------------------------------
# Đo lường
# ---------------------------------------------------------------------------

def measure_inter_branch(
    net,
    branches: Optional[List[InterBranchConfig]] = None,
    ping_count: int = 20,
    iperf_duration: int = 5,
    verbose: bool = True,
) -> Dict[str, InterBranchMetrics]:
    """Đo băng thông, độ trễ, rớt gói cho các cặp liên chi nhánh."""
    selected = branches or DEFAULT_INTER_BRANCHES
    results: Dict[str, InterBranchMetrics] = {}

    if verbose:
        _log("")
        _log("=== ĐO HIỆU NĂNG LIÊN CHI NHÁNH ===")

    for cfg in selected:
        src = _safe_node(net, cfg.src)
        if not src:
            _log_error(f"[skip] Không tìm thấy node: {cfg.src}")
            continue

        if verbose:
            _log(f"[{cfg.label}] {cfg.src} -> {cfg.dst} ({cfg.dst_ip})")

        ping_res = _ping(src, cfg.dst_ip, ping_count)
        tp = _iperf(net, cfg.src, cfg.dst, cfg.dst_ip, iperf_duration)

        m = InterBranchMetrics(
            label=cfg.label,
            src=cfg.src,
            dst=cfg.dst,
            dst_ip=cfg.dst_ip,
            bw_limit_mbps=cfg.bw_limit_mbps,
            throughput_mbps=tp,
            delay_ms=ping_res["avg_ms"],
            jitter_ms=ping_res["jitter_ms"],
            loss_pct=ping_res["loss_pct"],
        )
        results[cfg.label] = m

        if verbose:
            _log(
                f"  -> TP={_fmt(m.throughput_mbps,'.1f',' Mbps')} | "
                f"Delay={_fmt(m.delay_ms,'.3f',' ms')} | "
                f"Jitter={_fmt(m.jitter_ms,'.3f',' ms')} | "
                f"Loss={m.loss_pct:.1f}%"
            )

    return results


# ---------------------------------------------------------------------------
# In bảng tổng hợp
# ---------------------------------------------------------------------------

def print_inter_branch_table(results: Dict[str, InterBranchMetrics]) -> None:
    if not results:
        _log("[perf] Không có kết quả.")
        return
    headers = ["Cặp", "Throughput", "BW Limit", "Delay", "Jitter", "Packet Loss"]
    widths  = [8, 16, 12, 12, 12, 14]
    _log("=" * 74)
    _log("BẢNG HIỆU NĂNG LIÊN CHI NHÁNH")
    _log("=" * 74)
    _log("".join(h.ljust(w) for h, w in zip(headers, widths)))
    _log("-" * 74)
    for label, m in results.items():
        row = [
            label,
            _fmt(m.throughput_mbps, ".1f", " Mbps"),
            f"{m.bw_limit_mbps} Mbps",
            _fmt(m.delay_ms, ".3f", " ms"),
            _fmt(m.jitter_ms, ".3f", " ms"),
            f"{m.loss_pct:.1f}%",
        ]
        _log("".join(str(c).ljust(w) for c, w in zip(row, widths)))
    _log("=" * 74)


# ---------------------------------------------------------------------------
# Vẽ biểu đồ – 3 cột br1-1 / br1-2 / br1-3
# ---------------------------------------------------------------------------

def plot_inter_branch(
    results: Dict[str, InterBranchMetrics],
    output_path: str = _default_out("inter_branch_performance.png"),
    show: bool = False,
) -> Optional[str]:
    """
    Vẽ 3 subplot:
      1) Băng thông (Mbps) – bar chart + đường BW limit
      2) Độ trễ (ms)       – bar chart + error bar jitter
      3) Rớt gói (%)       – bar chart
    Mỗi subplot có 3 cột: br1-1, br1-2, br1-3.
    """
    if not HAS_MATPLOTLIB:
        _log_error("[perf] Matplotlib chưa có, bỏ qua vẽ biểu đồ.")
        return None
    if not results:
        _log_error("[perf] Không có dữ liệu để vẽ.")
        return None

    ordered = list(results.values())
    labels       = [m.label for m in ordered]
    throughputs  = [m.throughput_mbps or 0.0 for m in ordered]
    bw_limits    = [m.bw_limit_mbps for m in ordered]
    delays       = [m.delay_ms or 0.0 for m in ordered]
    jitters      = [m.jitter_ms or 0.0 for m in ordered]
    losses       = [m.loss_pct for m in ordered]

    n = len(labels)
    x = np.arange(n)
    colors = BAR_COLORS[:n]
    bar_w = 0.5

    # ---- Figure ----
    fig, axes = plt.subplots(1, 3, figsize=(14, 5))
    fig.patch.set_facecolor("#1E1E2E")
    fig.suptitle(
        "Inter-Branch Performance  (br1-1 | br1-2 | br1-3)",
        fontsize=13, fontweight="bold", color="white", y=1.01,
    )

    PANEL_BG  = "#2A2A3E"
    GRID_CLR  = "#3A3A5A"
    TEXT_CLR  = "#E0E0F0"
    TICK_CLR  = "#B0B0D0"

    def _style(ax, title: str, ylabel: str):
        ax.set_facecolor(PANEL_BG)
        ax.set_title(title, color=TEXT_CLR, fontsize=11, fontweight="bold", pad=8)
        ax.set_ylabel(ylabel, color=TICK_CLR, fontsize=9)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, color=TEXT_CLR, fontsize=10, fontweight="bold")
        ax.tick_params(axis="y", colors=TICK_CLR, labelsize=8)
        ax.yaxis.grid(True, color=GRID_CLR, linewidth=0.8, linestyle="--", alpha=0.7)
        ax.set_axisbelow(True)
        for spine in ax.spines.values():
            spine.set_edgecolor(GRID_CLR)

    # ---- 1) Throughput ----
    ax1 = axes[0]
    bars1 = ax1.bar(x, throughputs, width=bar_w, color=colors,
                    edgecolor="#FFFFFF22", linewidth=0.6, zorder=3)
    ax1.plot(x, bw_limits, "w--", linewidth=1.4, label="BW limit", zorder=4)
    # value labels
    for bar, val in zip(bars1, throughputs):
        ax1.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + max(throughputs) * 0.02,
                 f"{val:.1f}", ha="center", va="bottom", color=TEXT_CLR, fontsize=8)
    _style(ax1, "Băng thông (Throughput)", "Mbps")
    ax1.legend(fontsize=8, facecolor=PANEL_BG, edgecolor=GRID_CLR,
               labelcolor=TEXT_CLR, loc="upper left")

    # ---- 2) Độ trễ ----
    ax2 = axes[1]
    bars2 = ax2.bar(x, delays, width=bar_w, color=colors,
                    yerr=jitters, capsize=6,
                    error_kw={"ecolor": "#FFCC66", "elinewidth": 1.5, "capthick": 1.5},
                    edgecolor="#FFFFFF22", linewidth=0.6, zorder=3)
    for bar, val, jit in zip(bars2, delays, jitters):
        ax2.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + jit + max(delays) * 0.03,
                 f"{val:.2f}", ha="center", va="bottom", color=TEXT_CLR, fontsize=8)
    _style(ax2, "Độ trễ (Delay ± Jitter)", "ms")
    # chú thích jitter
    ax2.text(0.98, 0.97, "error bar = jitter", transform=ax2.transAxes,
             ha="right", va="top", color="#FFCC66", fontsize=7.5)

    # ---- 3) Rớt gói ----
    ax3 = axes[2]
    bars3 = ax3.bar(x, losses, width=bar_w, color=colors,
                    edgecolor="#FFFFFF22", linewidth=0.6, zorder=3)
    for bar, val in zip(bars3, losses):
        ypos = bar.get_height() + max(losses + [1]) * 0.03
        ax3.text(bar.get_x() + bar.get_width() / 2, ypos,
                 f"{val:.1f}%", ha="center", va="bottom", color=TEXT_CLR, fontsize=8)
    ax3.axhline(0, color=GRID_CLR, linewidth=0.8)
    _style(ax3, "Tỷ lệ rớt gói (Packet Loss)", "%")

    plt.tight_layout(rect=[0, 0, 1, 0.97])
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(str(out), dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    if show:
        plt.show()
    plt.close(fig)
    _log(f"[perf] Đã lưu biểu đồ: {out}")
    return str(out)


# ---------------------------------------------------------------------------
# Export JSON / CSV
# ---------------------------------------------------------------------------

def save_json(results: Dict[str, InterBranchMetrics], path: str) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"generated_at": int(time.time()), "results": {k: asdict(v) for k, v in results.items()}}
    p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _log(f"[perf] Đã lưu JSON: {p}")
    return str(p)


def save_csv(results: Dict[str, InterBranchMetrics], path: str) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["label","src","dst","dst_ip","bw_limit_mbps",
                    "throughput_mbps","delay_ms","jitter_ms","loss_pct"])
        for m in results.values():
            w.writerow([m.label, m.src, m.dst, m.dst_ip, m.bw_limit_mbps,
                        m.throughput_mbps, m.delay_ms, m.jitter_ms, m.loss_pct])
    _log(f"[perf] Đã lưu CSV: {p}")
    return str(p)


# ---------------------------------------------------------------------------
# Pipeline chính
# ---------------------------------------------------------------------------

def run_inter_branch_test(
    net,
    branches: Optional[List[InterBranchConfig]] = None,
    ping_count: int = 20,
    iperf_duration: int = 5,
    output_path: str = _default_out("inter_branch_performance.png"),
    show_plot: bool = False,
    json_output: Optional[str] = _default_out("inter_branch_performance.json"),
    csv_output:  Optional[str] = _default_out("inter_branch_performance.csv"),
) -> dict:
    """
    Pipeline đầy đủ:
      1) Đo hết các cặp liên chi nhánh
      2) In bảng tổng hợp
      3) Vẽ biểu đồ 3 cột
      4) Export JSON / CSV
    """
    _log("*** [perf] Bắt đầu đo liên chi nhánh ***")
    metrics = measure_inter_branch(
        net=net,
        branches=branches,
        ping_count=ping_count,
        iperf_duration=iperf_duration,
    )
    print_inter_branch_table(metrics)
    plot_inter_branch(metrics, output_path=output_path, show=show_plot)
    if json_output:
        save_json(metrics, json_output)
    if csv_output:
        save_csv(metrics, csv_output)
    _log("*** [perf] Hoàn thành. ***")
    return {k: asdict(v) for k, v in metrics.items()}


# ---------------------------------------------------------------------------
# Demo với dữ liệu giả (chạy độc lập, không cần Mininet)
# ---------------------------------------------------------------------------

def demo_plot(output_path: str = _default_out("inter_branch_demo.png")) -> None:
    fake = {
        "br1-1": InterBranchMetrics(
            label="br1-1", src="PC1", dst="PC2", dst_ip="10.1.1.2",
            bw_limit_mbps=300, throughput_mbps=247.3,
            delay_ms=1.234, jitter_ms=0.082, loss_pct=0.0,
        ),
        "br1-2": InterBranchMetrics(
            label="br1-2", src="PC1", dst="A1H1", dst_ip="10.2.10.1",
            bw_limit_mbps=300, throughput_mbps=198.7,
            delay_ms=3.456, jitter_ms=0.315, loss_pct=0.5,
        ),
        "br1-3": InterBranchMetrics(
            label="br1-3", src="PC1", dst="LS1S1", dst_ip="10.3.100.1",
            bw_limit_mbps=300, throughput_mbps=221.5,
            delay_ms=4.789, jitter_ms=0.524, loss_pct=1.0,
        ),
    }
    print_inter_branch_table(fake)
    plot_inter_branch(fake, output_path=output_path, show=False)
    save_json(fake, _default_out("inter_branch_demo.json"))
    save_csv(fake,  _default_out("inter_branch_demo.csv"))


if __name__ == "__main__":
    demo_plot()
