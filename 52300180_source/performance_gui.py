"""
GUI dieu khien Metro MPLS Performance Tool.

Chay:
    sudo python3 performance_gui.py
"""

from __future__ import annotations

import sys
import threading
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout
import tkinter as tk
from tkinter import messagebox, ttk

from mininet.log import setLogLevel
from mininet.net import Mininet
from mininet.node import OVSKernelSwitch
from mininet.link import TCLink

from branch1_flat.flat import config_flat_nodes
from branch2_tier3.tier3 import config_tier3_nodes
from branch3_spineleaf.spineLeaf import config_spineleaf_nodes
from metro_mpls_topo import (
    MetroEthernetTopo,
    _config_ce_pe_routing,
    _config_p_node_routes,
    _set_switches_standalone,
)
from utils.mpls_core import cleanup_frr, config_mpls_core, config_mpls_dynamic
from utils.performance_tool import (
    _default_output_path,
    measure_branch_performance,
    plot_performance_comparison,
    save_results_csv,
    save_results_json,
)


class PerformanceGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Metro MPLS Performance GUI")
        self.root.geometry("1080x760")
        self.root.minsize(980, 680)

        self.net: Mininet | None = None
        self.last_results = None
        self.running_task = False
        self._action_buttons: list[ttk.Button] = []

        self._configure_style()
        self._build_ui()
        self._set_status("San sang.")

    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("TLabel", font=("Segoe UI", 10))
        style.configure("TButton", font=("Segoe UI", 10), padding=(10, 6))
        style.configure("TLabelframe.Label", font=("Segoe UI", 10, "bold"))
        style.configure("Header.TLabel", font=("Segoe UI", 11, "bold"))
        style.configure("Status.TLabel", font=("Consolas", 10))

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text="Metro MPLS Performance Controller",
            style="Header.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        network_frame = ttk.LabelFrame(container, text="Network Control", padding=10)
        network_frame.pack(fill=tk.X, pady=(0, 10))
        self.btn_start = ttk.Button(
            network_frame, text="Khoi tao topology", command=self.start_network
        )
        self.btn_start.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_stop = ttk.Button(network_frame, text="Dung topology", command=self.stop_network)
        self.btn_stop.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_clear = ttk.Button(network_frame, text="Xoa log", command=self.clear_log)
        self.btn_clear.pack(side=tk.LEFT)

        perf_frame = ttk.LabelFrame(container, text="Performance Tool", padding=10)
        perf_frame.pack(fill=tk.X, pady=(0, 10))
        perf_frame.columnconfigure(1, weight=1)
        perf_frame.columnconfigure(3, weight=1)

        ttk.Label(perf_frame, text="Ping count").grid(row=0, column=0, sticky="w")
        ttk.Label(perf_frame, text="Iperf duration (s)").grid(row=0, column=2, sticky="w")
        self.ping_count_var = tk.StringVar(value="20")
        self.iperf_duration_var = tk.StringVar(value="5")
        ttk.Entry(perf_frame, textvariable=self.ping_count_var, width=14).grid(
            row=0, column=1, padx=6, sticky="w"
        )
        ttk.Entry(perf_frame, textvariable=self.iperf_duration_var, width=14).grid(
            row=0, column=3, padx=6, sticky="w"
        )

        self.btn_measure = ttk.Button(
            perf_frame,
            text="Do hieu nang tung branch",
            command=self.measure_branches,
        )
        self.btn_measure.grid(row=1, column=0, columnspan=2, pady=(10, 0), sticky="we")
        self.btn_plot = ttk.Button(
            perf_frame,
            text="Ve bieu do tu ket qua cuoi",
            command=self.plot_results,
        )
        self.btn_plot.grid(row=1, column=2, columnspan=2, pady=(10, 0), padx=(8, 0), sticky="we")
        self.btn_export = ttk.Button(
            perf_frame,
            text="Luu JSON + CSV",
            command=self.export_results,
        )
        self.btn_export.grid(row=2, column=0, columnspan=4, pady=(8, 0), sticky="we")

        test_frame = ttk.LabelFrame(
            container, text="Custom Test (Nhap nguon va dich)", padding=10
        )
        test_frame.pack(fill=tk.X, pady=(0, 10))
        test_frame.columnconfigure(1, weight=1)
        test_frame.columnconfigure(3, weight=1)

        self.src_var = tk.StringVar(value="PC1")
        self.dst_var = tk.StringVar(value="PC2")
        self.dst_ip_var = tk.StringVar(value="")
        self.custom_ping_count_var = tk.StringVar(value="5")
        self.custom_iperf_sec_var = tk.StringVar(value="5")

        ttk.Label(test_frame, text="Nguon (node)").grid(row=0, column=0, sticky="w")
        ttk.Entry(test_frame, textvariable=self.src_var, width=20).grid(
            row=0, column=1, padx=6, sticky="w"
        )
        ttk.Label(test_frame, text="Dich (node)").grid(row=0, column=2, sticky="w")
        ttk.Entry(test_frame, textvariable=self.dst_var, width=20).grid(
            row=0, column=3, padx=6, sticky="w"
        )

        ttk.Label(test_frame, text="Dich IP (tuy chon)").grid(row=1, column=0, sticky="w")
        ttk.Entry(test_frame, textvariable=self.dst_ip_var, width=20).grid(
            row=1, column=1, padx=6, sticky="w"
        )
        ttk.Label(test_frame, text="Ping count").grid(row=1, column=2, sticky="w")
        ttk.Entry(test_frame, textvariable=self.custom_ping_count_var, width=8).grid(
            row=1, column=3, padx=6, sticky="w"
        )
        ttk.Label(test_frame, text="Iperf (s)").grid(row=2, column=0, sticky="w")
        ttk.Entry(test_frame, textvariable=self.custom_iperf_sec_var, width=8).grid(
            row=2, column=1, padx=6, sticky="w"
        )

        self.btn_ping = ttk.Button(test_frame, text="Test Ping", command=self.run_custom_ping)
        self.btn_ping.grid(row=3, column=0, columnspan=2, pady=(10, 0), sticky="we")
        self.btn_iperf = ttk.Button(test_frame, text="Test Iperf", command=self.run_custom_iperf)
        self.btn_iperf.grid(row=3, column=2, columnspan=2, pady=(10, 0), padx=(8, 0), sticky="we")

        log_frame = ttk.LabelFrame(container, text="Man hinh hien thi", padding=10)
        log_frame.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(
            log_frame,
            wrap=tk.WORD,
            height=20,
            font=("Consolas", 10),
            bg="#111827",
            fg="#E5E7EB",
            insertbackground="#E5E7EB",
            relief=tk.FLAT,
            padx=8,
            pady=8,
        )
        log_scroll = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.progress = ttk.Progressbar(container, mode="indeterminate")
        self.progress.pack(fill=tk.X, pady=(8, 0))

        self.status_var = tk.StringVar(value="")
        ttk.Label(container, textvariable=self.status_var, style="Status.TLabel").pack(
            anchor="w", pady=(6, 0)
        )

        self._action_buttons = [
            self.btn_start,
            self.btn_stop,
            self.btn_measure,
            self.btn_plot,
            self.btn_export,
            self.btn_ping,
            self.btn_iperf,
        ]

    def clear_log(self) -> None:
        self.log_text.delete("1.0", tk.END)

    def _set_status(self, msg: str) -> None:
        self.status_var.set(f"Trang thai: {msg}")

    def _append_log(self, msg: str) -> None:
        self.log_text.insert(tk.END, msg.rstrip() + "\n")
        self.log_text.see(tk.END)

    def _run_in_thread(self, fn, description: str) -> None:
        if self.running_task:
            messagebox.showwarning("Dang chay", "Dang co tac vu khac. Vui long doi.")
            return

        self.running_task = True
        for btn in self._action_buttons:
            btn.configure(state=tk.DISABLED)
        self.btn_clear.configure(state=tk.NORMAL)
        self.progress.start(10)
        self._set_status(f"Dang chay: {description}")
        self._append_log(f"[RUN] {description}...")

        def worker():
            try:
                fn()
            except Exception:
                self.root.after(
                    0,
                    lambda: self._append_log(
                        "[ERROR]\n" + traceback.format_exc().strip()
                    ),
                )
            finally:
                self.root.after(0, self._finish_task)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_task(self) -> None:
        self.running_task = False
        self.progress.stop()
        for btn in self._action_buttons:
            btn.configure(state=tk.NORMAL)
        self._set_status("San sang.")
        self._append_log("[DONE]")

    def _capture_stdout(self, fn):
        class _RealtimeWriter:
            def __init__(self, emit):
                self._emit = emit
                self._buf = ""

            def write(self, data: str):
                if not data:
                    return 0
                self._buf += data
                while "\n" in self._buf:
                    line, self._buf = self._buf.split("\n", 1)
                    if line.strip():
                        self._emit(line)
                return len(data)

            def flush(self):
                if self._buf.strip():
                    self._emit(self._buf.strip())
                self._buf = ""

        writer = _RealtimeWriter(lambda line: self.root.after(0, lambda l=line: self._append_log(l)))
        with redirect_stdout(writer), redirect_stderr(writer):
            result = fn()
        writer.flush()
        return result

    def start_network(self) -> None:
        def task():
            if self.net is not None:
                self.root.after(0, lambda: self._append_log("[INFO] Topology da duoc khoi tao."))
                return

            self.root.after(0, lambda: self._append_log("[INFO] Khoi tao Mininet topology..."))
            topo = MetroEthernetTopo()
            net = Mininet(topo=topo, controller=None, switch=OVSKernelSwitch, link=TCLink)
            net.start()

            _set_switches_standalone(net)
            config_flat_nodes(net)
            config_tier3_nodes(net)
            self.root.after(0, lambda: self._append_log("[INFO] Cho STP hoi tu 15s..."))
            time.sleep(15)
            self.root.after(0, lambda: self._append_log("[INFO] Dang config Spine-Leaf + MPLS..."))
            config_spineleaf_nodes(net)
            config_mpls_core(net)
            config_mpls_dynamic(net)
            _config_ce_pe_routing(net)

            for node_name in ["SP1", "SP2", "LF1", "LF2", "LF3"]:
                net.get(node_name).cmd("sysctl -w net.ipv4.ip_forward=1")

            _config_p_node_routes(net)
            for node_name in [
                "CE1",
                "CE2",
                "CE3",
                "PE1",
                "PE2",
                "PE3",
                "P1",
                "P2",
                "P3",
                "P4",
                "CORE1",
                "CORE2",
                "SP1",
                "SP2",
                "LF1",
                "LF2",
                "LF3",
            ]:
                node = net.get(node_name)
                node.cmd("iptables -P FORWARD ACCEPT")
                node.cmd("iptables -F FORWARD")

            self.net = net
            self.root.after(0, lambda: self._append_log("[OK] Topology da san sang."))

        self._run_in_thread(task, "Khoi tao topology")

    def stop_network(self) -> None:
        def task():
            if self.net is None:
                self.root.after(0, lambda: self._append_log("[INFO] Topology chua duoc khoi tao."))
                return
            cleanup_frr(self.net)
            self.net.stop()
            self.net = None
            self.root.after(0, lambda: self._append_log("[OK] Da dung topology."))

        self._run_in_thread(task, "Dung topology")

    def measure_branches(self) -> None:
        def task():
            if self.net is None:
                self.root.after(0, lambda: messagebox.showerror("Loi", "Can khoi tao topology truoc."))
                return
            ping_count = int(self.ping_count_var.get())
            iperf_duration = int(self.iperf_duration_var.get())

            def run_measure():
                return measure_branch_performance(
                    self.net, ping_count=ping_count, iperf_duration=iperf_duration, verbose=True
                )

            results = self._capture_stdout(run_measure)
            self.last_results = results
            self.root.after(0, lambda: self._append_log("[OK] Da do xong hieu nang branch."))

        self._run_in_thread(task, "Do hieu nang branch")

    def plot_results(self) -> None:
        def task():
            if not self.last_results:
                self.root.after(0, lambda: messagebox.showerror("Loi", "Chua co ket qua de ve."))
                return
            out = _default_output_path("mpls_performance_gui.png")
            img = plot_performance_comparison(self.last_results, output_path=out, show=False)
            self.root.after(0, lambda: self._append_log(f"[OK] Da ve bieu do: {img}"))

        self._run_in_thread(task, "Ve bieu do")

    def export_results(self) -> None:
        def task():
            if not self.last_results:
                self.root.after(0, lambda: messagebox.showerror("Loi", "Chua co ket qua de luu."))
                return
            json_path = _default_output_path("mpls_performance_gui.json")
            csv_path = _default_output_path("mpls_performance_gui.csv")
            save_results_json(self.last_results, json_path)
            save_results_csv(self.last_results, csv_path)
            self.root.after(
                0,
                lambda: self._append_log(f"[OK] Da luu:\n- {json_path}\n- {csv_path}"),
            )

        self._run_in_thread(task, "Luu ket qua")

    def _resolve_target(self, dst_name: str, dst_ip_raw: str) -> str:
        if dst_ip_raw.strip():
            return dst_ip_raw.strip()
        if self.net is None:
            raise RuntimeError("Topology chua khoi tao.")
        dst_node = self.net.get(dst_name)
        ip_addr = dst_node.IP()
        if not ip_addr:
            raise RuntimeError(f"Node dich {dst_name} khong co IP.")
        return ip_addr

    def run_custom_ping(self) -> None:
        def task():
            if self.net is None:
                self.root.after(0, lambda: messagebox.showerror("Loi", "Can khoi tao topology truoc."))
                return
            src_name = self.src_var.get().strip()
            dst_name = self.dst_var.get().strip()
            dst_ip = self._resolve_target(dst_name, self.dst_ip_var.get())
            count = int(self.custom_ping_count_var.get())
            src = self.net.get(src_name)
            out = src.cmd(f"ping -c {count} {dst_ip} 2>&1")
            self.root.after(
                0,
                lambda: self._append_log(
                    f"[PING] {src_name} -> {dst_name} ({dst_ip})\n{out.strip()}"
                ),
            )

        self._run_in_thread(task, "Custom ping")

    def run_custom_iperf(self) -> None:
        def task():
            if self.net is None:
                self.root.after(0, lambda: messagebox.showerror("Loi", "Can khoi tao topology truoc."))
                return
            src_name = self.src_var.get().strip()
            dst_name = self.dst_var.get().strip()
            dst_ip = self._resolve_target(dst_name, self.dst_ip_var.get())
            duration = int(self.custom_iperf_sec_var.get())

            src = self.net.get(src_name)
            dst = self.net.get(dst_name)
            dst.cmd('pkill -f "iperf -s" 2>/dev/null; sleep 0.2')
            dst.cmd("iperf -s -u -p 5201 &")
            time.sleep(0.4)
            # Tranh loi "IPG delay target of inf secs too large" tren mot so ban iperf.
            out = src.cmd(f"iperf -c {dst_ip} -u -b 1000M -t {duration} -p 5201 2>&1")
            if "IPG delay target of inf secs too large" in out or "error" in out.lower():
                dst.cmd('pkill -f "iperf -s" 2>/dev/null; sleep 0.2')
                dst.cmd("iperf -s -p 5202 &")
                time.sleep(0.3)
                out = src.cmd(f"iperf -c {dst_ip} -t {duration} -p 5202 2>&1")
            dst.cmd('pkill -f "iperf -s" 2>/dev/null')

            self.root.after(
                0,
                lambda: self._append_log(
                    f"[IPERF] {src_name} -> {dst_name} ({dst_ip}), {duration}s\n{out.strip()}"
                ),
            )

        self._run_in_thread(task, "Custom iperf")


def main() -> None:
    setLogLevel("info")
    root = tk.Tk()
    app = PerformanceGUI(root)

    def on_close():
        if app.net is not None:
            if not messagebox.askyesno(
                "Xac nhan", "Topology dang chay. Ban muon dung topology va thoat?"
            ):
                return
            try:
                cleanup_frr(app.net)
                app.net.stop()
            except Exception:
                pass
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
