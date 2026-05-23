from mininet.topo import Topo
from mininet.net import Mininet
from mininet.node import OVSKernelSwitch
from mininet.cli import CLI
from mininet.log import setLogLevel, info
from mininet.link import TCLink
import time

from branch1_flat.flat import add_flat_topology, config_flat_nodes
from branch2_tier3.tier3 import add_tier3_topology, config_tier3_nodes
from branch3_spineleaf.spineLeaf import add_spine_leaf_topology, config_spineleaf_nodes
from utils.mpls_core import (add_mpls_core_topology, config_mpls_core,
                              config_mpls_dynamic, cleanup_frr)
from utils.performance_tool import run_full_performance_test

# ═══════════════════════════════════════════════════════════
#  Subnet map
#   Branch 1 (Flat LAN)  : 10.1.1.0/24   GW=10.1.1.254  (CE1)
#   Branch 2 VLAN10/20/30: 10.2.10/20/30.0/24  GW=10.2.X.254 (CORE1)
#   Branch 3 (DC servers): 10.3.100.0/24  GW=10.3.100.254 (Leaf anycast)
#
#  CE↔PE P2P links
#   CE1 172.16.1.1/30  ↔  PE1 172.16.1.2/30   (300 Mbps)
#   CE2 172.16.2.1/30  ↔  PE2 172.16.2.2/30   (600 Mbps)
#   CE3 172.16.3.1/30  ↔  PE3 172.16.3.2/30   (1 Gbps)
# ═══════════════════════════════════════════════════════════

B1_SUBNETS  = ['10.1.1.0/24']
B2_SUBNETS  = ['10.2.10.0/24', '10.2.20.0/24', '10.2.30.0/24']
B3_SUBNETS  = ['10.3.100.0/24']
ALL_BRANCH_SUBNETS = B1_SUBNETS + B2_SUBNETS + B3_SUBNETS

CE1_WAN = '172.16.1.1'; PE1_WAN = '172.16.1.2'
CE2_WAN = '172.16.2.1'; PE2_WAN = '172.16.2.2'
CE3_WAN = '172.16.3.1'; PE3_WAN = '172.16.3.2'

PE1_LO = '10.0.0.1'; PE2_LO = '10.0.0.2'; PE3_LO = '10.0.0.3'


# ─────────────────────────────────────────────────────────
class MetroEthernetTopo(Topo):
    def build(self, **_opts):
        ce1 = add_flat_topology(self)
        ce2 = add_tier3_topology(self)
        ce3 = add_spine_leaf_topology(self)
        mpls = add_mpls_core_topology(self)
        pe1, pe2, pe3 = mpls[:3]
        self.addLink(ce1, pe1, bw=300)
        self.addLink(ce2, pe2, bw=600)
        self.addLink(ce3, pe3, bw=1000)


# ─────────────────────────────────────────────────────────
class MetroCLI(CLI):
    """
    Custom command cho Metro MPLS:
      mininet> tool
    """

    def do_tool(self, line):
        """
        Chay full performance test bang 1 lenh:
          mininet> tool
          mininet> tool 30 8
        """
        ping_count = 20
        iperf_duration = 5

        args = line.split()
        if len(args) >= 1:
            try:
                ping_count = int(args[0])
            except ValueError:
                info('*** [tool] ping_count khong hop le, dung mac dinh 20\n')
        if len(args) >= 2:
            try:
                iperf_duration = int(args[1])
            except ValueError:
                info('*** [tool] iperf_duration khong hop le, dung mac dinh 5\n')

        info('*** [tool] Running full performance test...\n')
        run_full_performance_test(
            self.mn,
            ping_count=ping_count,
            iperf_duration=iperf_duration,
        )
        info('*** [tool] Done.\n')

    def help_tool(self):
        info('*** tool [ping_count] [iperf_duration]\n')
        info('***   Vi du: tool 30 8\n')


# ─────────────────────────────────────────────────────────
def _set_switches_standalone(net):
    for sw in ['SW1', 'DIST1', 'DIST2', 'ACC1', 'ACC2', 'ACC3']:
        node = net.get(sw)
        if node:
            node.cmd(f'ovs-vsctl set-fail-mode {sw} standalone')


# ─────────────────────────────────────────────────────────
def _last_eth(node):
    """Trả về tên interface eth cuối cùng của node."""
    intfs = [i for i in node.intfNames() if i != 'lo' and 'eth' in i]
    return intfs[-1]


# ─────────────────────────────────────────────────────────
def _verify_mpls_routes(net):
    """
    Kiểm tra các recursive routes via PE loopback có resolve được không.
    Log warning rõ ràng nếu OSPF+LDP chưa converge đủ.
    """
    checks = [
        ('PE1', ['10.0.0.2', '10.0.0.3']),
        ('PE2', ['10.0.0.1', '10.0.0.3']),
        ('PE3', ['10.0.0.1', '10.0.0.2']),
    ]
    all_ok = True
    for pe_name, targets in checks:
        pe = net.get(pe_name)
        for lo in targets:
            out = pe.cmd(f'ip route get {lo} 2>/dev/null')
            if 'unreachable' in out or 'Network is unreachable' in out or not out.strip():
                info(f'*** [WARNING] {pe_name}: route to {lo} UNRESOLVED — '
                     f'OSPF+LDP may not have fully converged.\n')
                all_ok = False
    if all_ok:
        info('*** [CE-PE] All PE loopback routes resolved via MPLS. ✓\n')
    else:
        info('*** [CE-PE] Some MPLS routes unresolved — inter-branch ping may fail.\n')
        info('***         Tip: wait 10-20s then re-run: py _config_ce_pe_routing(net)\n')
    return all_ok


def _config_ce_pe_routing(net):
    """
    Cấu hình IP P2P và routing đầy đủ cho các CE và PE.
    Gọi SAU config_mpls_dynamic() để OSPF đã cài route loopback vào kernel.

    Traffic flow ví dụ PC1 → LS1S1:
      PC1 → CE1(GW) → PE1(via MPLS LSP to PE3) → PE3 → CE3 → Spine → LS1S1

    Mỗi PE phải biết:
      - Subnet của branch mình (connected qua CE, P2P link)
      - Subnet của các branch khác (via MPLS LSP đến PE loopback tương ứng)
    Mỗi CE phải biết:
      - Default route về phía PE (để forward mọi traffic WAN)
      - Hoặc: specific routes đến từng branch khác qua PE
    """
    ce1 = net.get('CE1')
    pe1 = net.get('PE1')
    ce2 = net.get('CE2')
    pe2 = net.get('PE2')
    ce3 = net.get('CE3')
    pe3 = net.get('PE3')

    # ── BƯỚC 1: Gán IP P2P CE↔PE ────────────────────────────────────────
    # CE1-ethLast ↔ PE1-ethLast  (dùng _last_eth để tránh hardcode)
    ce1_wan_intf = _last_eth(ce1)
    ce1.cmd(f'ip addr flush dev {ce1_wan_intf}')
    ce1.cmd(f'ip addr add {CE1_WAN}/30 dev {ce1_wan_intf}')

    pe1_ce_intf = _last_eth(pe1)
    pe1.cmd(f'ip addr flush dev {pe1_ce_intf}')
    pe1.cmd(f'ip addr add {PE1_WAN}/30 dev {pe1_ce_intf}')

    # CE2-ethLast ↔ PE2-ethLast
    ce2_wan_intf = _last_eth(ce2)
    ce2.cmd(f'ip addr flush dev {ce2_wan_intf}')
    ce2.cmd(f'ip addr add {CE2_WAN}/30 dev {ce2_wan_intf}')

    pe2_ce_intf = _last_eth(pe2)
    pe2.cmd(f'ip addr flush dev {pe2_ce_intf}')
    pe2.cmd(f'ip addr add {PE2_WAN}/30 dev {pe2_ce_intf}')

    # CE3-ethLast ↔ PE3-ethLast
    ce3_wan_intf = _last_eth(ce3)
    ce3.cmd(f'ip addr flush dev {ce3_wan_intf}')
    ce3.cmd(f'ip addr add {CE3_WAN}/30 dev {ce3_wan_intf}')

    pe3_ce_intf = _last_eth(pe3)
    pe3.cmd(f'ip addr flush dev {pe3_ce_intf}')
    pe3.cmd(f'ip addr add {PE3_WAN}/30 dev {pe3_ce_intf}')

    info(f'*** [CE-PE] WAN interfaces: CE1={ce1_wan_intf} CE2={ce2_wan_intf} CE3={ce3_wan_intf}\n')

    # ── BƯỚC 2: CE routing ───────────────────────────────────────────────
    # CE1: default về PE1, biết các branch khác qua PE1 (MPLS backbone)
    ce1.cmd('sysctl -w net.ipv4.ip_forward=1')
    ce1.cmd('ip route del default 2>/dev/null || true')
    ce1.cmd(f'ip route add default via {PE1_WAN}')
    # Subnet nội bộ Branch1 (connected qua SW1)
    ce1_lan_intf = [i for i in ce1.intfNames() if i != 'lo' and i != ce1_wan_intf][0]
    ce1.cmd(f'ip route add 10.1.1.0/24 dev {ce1_lan_intf} 2>/dev/null || true')
    # Cross-branch: CE1 gửi về PE1 để PE1 forward qua MPLS
    for s in B2_SUBNETS + B3_SUBNETS:
        ce1.cmd(f'ip route add {s} via {PE1_WAN} 2>/dev/null || true')

    # CE2: default về PE2 (WAN)
    # KHÔNG add lại B2 internal routes — tier3.py đã cài qua CORE1 (10.2.99.1)
    ce2.cmd('sysctl -w net.ipv4.ip_forward=1')
    ce2.cmd('ip route del default 2>/dev/null || true')
    ce2.cmd(f'ip route add default via {PE2_WAN}')
    # Cross-branch: CE2 gửi về PE2 để PE2 forward qua MPLS
    for s in B1_SUBNETS + B3_SUBNETS:
        ce2.cmd(f'ip route add {s} via {PE2_WAN} 2>/dev/null || true')

    # CE3: default về SP1 (intra-DC) vẫn giữ nguyên từ spineLeaf.py
    #       Thêm specific routes về B1/B2 via PE3 WAN
    ce3.cmd('sysctl -w net.ipv4.ip_forward=1')
    for s in B1_SUBNETS + B2_SUBNETS:
        ce3.cmd(f'ip route add {s} via {PE3_WAN} 2>/dev/null || true')
    # Explicit route về DC server subnet (redundancy, spineLeaf.py cũng đã add)
    for s in B3_SUBNETS:
        ce3.cmd(f'ip route add {s} via 10.3.99.2 metric 10 2>/dev/null || true')
        ce3.cmd(f'ip route add {s} via 10.3.99.6 metric 20 2>/dev/null || true')
    # P2P WAN subnets của các CE khác (để ICMP return path qua PE3 hoạt động)
    ce3.cmd(f'ip route add 172.16.1.0/30 via {PE3_WAN} 2>/dev/null || true')
    ce3.cmd(f'ip route add 172.16.2.0/30 via {PE3_WAN} 2>/dev/null || true')

    # ── BƯỚC 3: PE routing — via P node trực tiếp (không dùng recursive PE_LO) ─
    # Linux kernel có thể không resolve được multi-level recursive static routes.
    # Fix: dùng direct nexthop đến P node kết nối, P node đã có routes đến branch.
    #
    # PE1 connections: P1(10.1.1.2) P2(10.1.2.2)
    #   B2 via P1 → P1 routes B2 to PE2       B3 via P2 → P2 routes B3 to PE3
    # PE2 connections: P1(10.1.3.2) P3(10.1.4.2)
    #   B1 via P1 → P1 routes B1 to PE1       B3 via P3 → P3 routes B3 to P2 → PE3
    # PE3 connections: P2(10.1.5.2) P4(10.1.6.2)
    #   B1 via P2 → P2 routes B1 to PE1       B2 via P4 → P4 routes B2 to P3 → PE2

    # PE1: Branch1 via CE1 (connected), Branch2 via P1, Branch3 via P2
    pe1.cmd(f'ip route replace 10.1.1.0/24 via {CE1_WAN}')
    for s in B2_SUBNETS:
        pe1.cmd(f'ip route replace {s} via 10.100.1.2')   # P1 → PE2
    for s in B3_SUBNETS:
        pe1.cmd(f'ip route replace {s} via 10.100.2.2')   # P2 → PE3
    pe1.cmd('ip route replace 172.16.2.0/30 via 10.100.1.2')  # CE2 WAN
    pe1.cmd('ip route replace 172.16.3.0/30 via 10.100.2.2')  # CE3 WAN

    # PE2: Branch2 via CE2 (connected), Branch1 via P1, Branch3 via P3
    for s in B2_SUBNETS:
        pe2.cmd(f'ip route replace {s} via {CE2_WAN}')
    for s in B1_SUBNETS:
        pe2.cmd(f'ip route replace {s} via 10.100.3.2')   # P1 → PE1
    for s in B3_SUBNETS:
        pe2.cmd(f'ip route replace {s} via 10.100.4.2')   # P3 → P2 → PE3
    pe2.cmd('ip route replace 172.16.1.0/30 via 10.100.3.2')  # CE1 WAN
    pe2.cmd('ip route replace 172.16.3.0/30 via 10.100.4.2')  # CE3 WAN

    # PE3: Branch3 via CE3 (connected), Branch1 via P2, Branch2 via P4
    for s in B3_SUBNETS:
        pe3.cmd(f'ip route replace {s} via {CE3_WAN}')
    for s in B1_SUBNETS:
        pe3.cmd(f'ip route replace {s} via 10.100.5.2')   # P2 → PE1
    for s in B2_SUBNETS:
        pe3.cmd(f'ip route replace {s} via 10.100.6.2')   # P4 → P3 → PE2
    pe3.cmd('ip route replace 172.16.1.0/30 via 10.100.5.2')  # CE1 WAN
    pe3.cmd('ip route replace 172.16.2.0/30 via 10.100.6.2')  # CE2 WAN


    info('*** [CE-PE] Routing configured for all branches.\n')
    info(f'***   PE1 routes: {pe1.cmd("ip route show | grep -v ospf | wc -l").strip()} entries\n')
    info(f'***   PE2 routes: {pe2.cmd("ip route show | grep -v ospf | wc -l").strip()} entries\n')
    info(f'***   PE3 routes: {pe3.cmd("ip route show | grep -v ospf | wc -l").strip()} entries\n')

    # ── BƯỚC 4: Verify recursive MPLS routes ────────────────────────────
    _verify_mpls_routes(net)


# ─────────────────────────────────────────────────────────
def _config_p_node_routes(net):
    """
    Thêm IP routes trên P nodes để forward branch traffic.

    Vấn đề: LDP có thể không cài MPLS labels → P nodes chỉ biết
    route MPLS core, không biết branch subnets → drop packet.

    Fix: static IP routes trên P nodes → core hoạt động như plain IP.

    P1: PE1(10.1.1.x) PE2(10.1.3.x) P2(10.1.7.x) P3(10.1.8.x) P4(10.1.9.x)
    P2: PE1(10.1.2.x) PE3(10.1.5.x) P1(10.1.7.x) P3(10.1.10.x) P4(10.1.11.x)
    P3: PE2(10.1.4.x) P1(10.1.8.x)  P2(10.1.10.x) P4(10.1.12.x)
    P4: PE3(10.1.6.x) P1(10.1.9.x)  P2(10.1.11.x) P3(10.1.12.x)
    """
    p1 = net.get('P1'); p2 = net.get('P2')
    p3 = net.get('P3'); p4 = net.get('P4')

    def _r(node, subnet, via):
        node.cmd(f'ip route add {subnet} via {via} 2>/dev/null || true')

    # Branch subnets
    for s in B1_SUBNETS:
        _r(p1, s, '10.100.1.1')   # P1 → PE1
        _r(p2, s, '10.100.2.1')   # P2 → PE1
        _r(p3, s, '10.100.8.1')   # P3 → P1 → PE1
        _r(p4, s, '10.100.9.1')   # P4 → P1 → PE1

    for s in B2_SUBNETS:
        _r(p1, s, '10.100.3.1')   # P1 → PE2
        _r(p2, s, '10.100.7.1')   # P2 → P1 → PE2
        _r(p3, s, '10.100.4.1')   # P3 → PE2
        _r(p4, s, '10.100.12.1')  # P4 → P3 → PE2

    for s in B3_SUBNETS:
        _r(p1, s, '10.100.7.2')   # P1 → P2 → PE3
        _r(p2, s, '10.100.5.1')   # P2 → PE3
        _r(p3, s, '10.100.10.1')  # P3 → P2 → PE3
        _r(p4, s, '10.100.6.1')   # P4 → PE3

    # WAN P2P subnets (172.16.x.0/30) — cần cho ICMP return path
    for node, wan, via in [
        (p1, '172.16.1.0/30', '10.100.1.1'), (p1, '172.16.2.0/30', '10.100.3.1'), (p1, '172.16.3.0/30', '10.100.7.2'),
        (p2, '172.16.1.0/30', '10.100.2.1'), (p2, '172.16.2.0/30', '10.100.7.1'), (p2, '172.16.3.0/30', '10.100.5.1'),
        (p3, '172.16.1.0/30', '10.100.8.1'), (p3, '172.16.2.0/30', '10.100.4.1'), (p3, '172.16.3.0/30', '10.100.10.1'),
        (p4, '172.16.1.0/30', '10.100.9.1'), (p4, '172.16.2.0/30', '10.100.12.1'),(p4, '172.16.3.0/30', '10.100.6.1'),
    ]:
        _r(node, wan, via)

    info('*** [P-routes] Branch IP routes installed on P1/P2/P3/P4.\n')


# ─────────────────────────────────────────────────────────
def run():
    topo = MetroEthernetTopo()
    net = Mininet(topo=topo, controller=None,
                  switch=OVSKernelSwitch, link=TCLink)
    net.start()

    info('*** [1] OVS switches → standalone mode\n')
    _set_switches_standalone(net)

    info('*** [2] Branch 1: Flat LAN\n')
    config_flat_nodes(net)

    info('*** [3] Branch 2: 3-Tier\n')
    config_tier3_nodes(net)

    info('*** Waiting STP convergence (15s)...\n')
    time.sleep(15)

    info('*** [4] Branch 3: Spine-Leaf DC\n')
    config_spineleaf_nodes(net)

    info('*** [5] MPLS Core bootstrap (kernel modules + P2P IPs)\n')
    config_mpls_core(net)

    info('*** [6] Dynamic MPLS: OSPF + LDP (waiting up to 90s)...\n')
    config_mpls_dynamic(net)

    # PHẢI chạy SAU config_mpls_dynamic — cần OSPF route 10.0.0.X đã có
    info('*** [7] CE↔PE routing (Metro Ethernet L3)\n')
    _config_ce_pe_routing(net)

    info('*** [8] Đảm bảo ip_forward trên toàn bộ Spine/Leaf DC\n')
    for n_name in ['SP1', 'SP2', 'LF1', 'LF2', 'LF3']:
        net.get(n_name).cmd('sysctl -w net.ipv4.ip_forward=1')

    info('*** [9] P node IP routes (fallback khi LDP không cài MPLS labels)\n')
    _config_p_node_routes(net)

    info('*** [10] Xóa iptables FORWARD rules trên tất cả routing nodes\n')
    routing_nodes = ['CE1', 'CE2', 'CE3',
                     'PE1', 'PE2', 'PE3',
                     'P1', 'P2', 'P3', 'P4',
                     'CORE1', 'CORE2',
                     'SP1', 'SP2', 'LF1', 'LF2', 'LF3']
    for n_name in routing_nodes:
        node = net.get(n_name)
        if node:
            node.cmd('iptables -P FORWARD ACCEPT')
            node.cmd('iptables -F FORWARD')

    info('\n*** Ready. Test commands:\n')
    info('  [Nội bộ]\n')
    info('    mininet> PC1 ping -c 2 PC2\n')
    info('    mininet> A1H1 ping -c 2 A1H2\n')
    info('    mininet> A1H1 ping -c 2 A2H1\n')
    info('    mininet> LS1S1 ping -c 2 LS2S1\n')
    info('  [Liên chi nhánh]\n')
    info('    mininet> PC1 ping -c 2 10.2.10.1\n')
    info('    mininet> PC1 ping -c 2 10.3.100.1\n')
    info('    mininet> A1H1 ping -c 2 10.3.100.1\n')
    info('    mininet> LS1S1 ping -c 2 10.1.1.1\n')
    info('    mininet> LS1S1 ping -c 2 10.2.10.1\n')
    info('  [Debug]\n')
    info('    mininet> PE1 ip route show 10.3.100.0/24\n')
    info('    mininet> CE1 ip route show\n')
    MetroCLI(net)

    cleanup_frr(net)
    net.stop()


if __name__ == '__main__':
    setLogLevel('info')
    run()
