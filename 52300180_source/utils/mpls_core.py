"""
mpls_core.py — MPLS Backbone động: 3 PE + 4 P (full-mesh) + OSPF + LDP (FRR)
==============================================================================

Kiến trúc:
  - 3 PE (Provider Edge): PE1, PE2, PE3 — kết nối với CE của từng chi nhánh
  - 4 P  (Provider/Transit): P1, P2, P3, P4 — kết nối full-mesh với nhau
  - Mỗi PE dual-uplink vào 2 P nodes khác nhau → đảm bảo redundancy

Topology links:
  PE1 ↔ P1 (10.1.1.x)     PE2 ↔ P1 (10.1.3.x)     PE3 ↔ P2 (10.1.5.x)
  PE1 ↔ P2 (10.1.2.x)     PE2 ↔ P3 (10.1.4.x)     PE3 ↔ P4 (10.1.6.x)
  P full-mesh (6 links):
    P1↔P2 (10.1.7.x)   P1↔P3 (10.1.8.x)   P1↔P4 (10.1.9.x)
    P2↔P3 (10.1.10.x)  P2↔P4 (10.1.11.x)  P3↔P4 (10.1.12.x)

Loopbacks (LSR-ID + OSPF router-id + LDP transport address):
  PE1: 10.0.0.1/32   PE2: 10.0.0.2/32   PE3: 10.0.0.3/32
  P1:  10.0.0.11/32  P2:  10.0.0.12/32  P3:  10.0.0.13/32  P4: 10.0.0.14/32

Dynamic Protocol Stack (via FRR):
  OSPF area 0  →  phân phối loopback /32 và P2P routes đến mọi node (thay static underlay)
  LDP          →  tự phân bổ labels, cài ILM vào kernel, tạo LSP tunnel PE↔PE
  FRR reconverge khi link fail → cả chiều đi và chiều về đều tự cập nhật (bidirectional FRR)

Yêu cầu:
  sudo apt install frr
  sudo sed -i 's/ospfd=no/ospfd=yes/' /etc/frr/daemons
  sudo sed -i 's/ldpd=no/ldpd=yes/'  /etc/frr/daemons
"""

import os
import time
import shutil
from mininet.log import info


# ================================================================
# FRR binary detection
# ================================================================

_FRR_SEARCH_DIRS = [
    '/usr/lib/frr',
    '/usr/local/lib/frr',
    '/usr/sbin',
    '/usr/local/sbin',
]

def _find_frr_bin(name):
    """
    Trả về đường dẫn tuyệt đối của FRR binary (zebra/ospfd/ldpd).
    Tìm theo thứ tự: /usr/lib/frr → /usr/sbin → shutil.which.
    Trả về tên bare nếu không tìm thấy (sẽ fail rõ ràng hơn).
    """
    for d in _FRR_SEARCH_DIRS:
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    found = shutil.which(name)
    return found if found else name


def check_frr_installed():
    """
    Kiểm tra FRR đã cài và các daemon cần thiết có sẵn không.
    Gọi trước config_mpls_dynamic() để fail fast với thông báo rõ ràng.
    """
    missing = []
    for d in ('zebra', 'ospfd', 'ldpd'):
        if not _find_frr_bin(d) or not os.path.isfile(_find_frr_bin(d)):
            missing.append(d)
    if missing:
        info(f'*** [FRR] ERROR: Không tìm thấy binary: {missing}\n')
        info('***        Chạy: sudo apt install -y frr frr-pythontools\n')
        info('***              sudo sed -i \'s/ospfd=no/ospfd=yes/\' /etc/frr/daemons\n')
        info('***              sudo sed -i \'s/ldpd=no/ldpd=yes/\' /etc/frr/daemons\n')
        return False
    info(f'*** [FRR] Binaries OK: zebra={_find_frr_bin("zebra")}\n')
    return True


# ================================================================
# SECTION 1 — Topology
# ================================================================

def add_mpls_core_topology(topo):
    """
    Tạo 3 PE + 4 P nodes với full-mesh giữa các P.

    Interface order (quan trọng để IP assignment khớp):
      PE1: eth0→P1, eth1→P2
      PE2: eth0→P1, eth1→P3
      PE3: eth0→P2, eth1→P4
      P1:  eth0→PE1, eth1→PE2, eth2→P2, eth3→P3, eth4→P4
      P2:  eth0→PE1, eth1→PE3, eth2→P1, eth3→P3, eth4→P4
      P3:  eth0→PE2, eth1→P1,  eth2→P2, eth3→P4
      P4:  eth0→PE3, eth1→P1,  eth2→P2, eth3→P3

    Returns: [pe1, pe2, pe3, p1, p2, p3, p4]
    """
    pe1 = topo.addHost('PE1')
    pe2 = topo.addHost('PE2')
    pe3 = topo.addHost('PE3')

    p1 = topo.addHost('P1')
    p2 = topo.addHost('P2')
    p3 = topo.addHost('P3')
    p4 = topo.addHost('P4')

    # PE ↔ P uplinks (1 Gbps, dual-homed per PE)
    topo.addLink(pe1, p1, bw=1000)   # PE1-eth0 ↔ P1-eth0   subnet 10.1.1.x
    topo.addLink(pe1, p2, bw=1000)   # PE1-eth1 ↔ P2-eth0   subnet 10.1.2.x
    topo.addLink(pe2, p1, bw=1000)   # PE2-eth0 ↔ P1-eth1   subnet 10.1.3.x
    topo.addLink(pe2, p3, bw=1000)   # PE2-eth1 ↔ P3-eth0   subnet 10.1.4.x
    topo.addLink(pe3, p2, bw=1000)   # PE3-eth0 ↔ P2-eth1   subnet 10.1.5.x
    topo.addLink(pe3, p4, bw=1000)   # PE3-eth1 ↔ P4-eth0   subnet 10.1.6.x

    # P full-mesh backbone (2 Gbps, 6 links)
    topo.addLink(p1, p2, bw=2000)    # P1-eth2  ↔ P2-eth2   subnet 10.1.7.x
    topo.addLink(p1, p3, bw=2000)    # P1-eth3  ↔ P3-eth1   subnet 10.1.8.x
    topo.addLink(p1, p4, bw=2000)    # P1-eth4  ↔ P4-eth1   subnet 10.1.9.x
    topo.addLink(p2, p3, bw=2000)    # P2-eth3  ↔ P3-eth2   subnet 10.1.10.x
    topo.addLink(p2, p4, bw=2000)    # P2-eth4  ↔ P4-eth2   subnet 10.1.11.x
    topo.addLink(p3, p4, bw=2000)    # P3-eth3  ↔ P4-eth3   subnet 10.1.12.x

    return [pe1, pe2, pe3, p1, p2, p3, p4]


# ================================================================
# SECTION 2 — Addressing tables
# ================================================================

MPLS_NODES = ['PE1', 'PE2', 'PE3', 'P1', 'P2', 'P3', 'P4']

# Loopback IPs — LSR-ID, OSPF router-id, LDP transport address
LOOPBACKS = {
    'PE1': '10.0.0.1/32',
    'PE2': '10.0.0.2/32',
    'PE3': '10.0.0.3/32',
    'P1':  '10.0.0.11/32',
    'P2':  '10.0.0.12/32',
    'P3':  '10.0.0.13/32',
    'P4':  '10.0.0.14/32',
}

# P2P link IPs — theo đúng thứ tự addLink ở Section 1
# Format: (nodeA, intfA, ipA/prefix, nodeB, intfB, ipB/prefix)
P2P_LINKS = [
    ('PE1', 'PE1-eth0', '10.100.1.1/30',  'P1',  'P1-eth0',  '10.100.1.2/30'),
    ('PE1', 'PE1-eth1', '10.100.2.1/30',  'P2',  'P2-eth0',  '10.100.2.2/30'),
    ('PE2', 'PE2-eth0', '10.100.3.1/30',  'P1',  'P1-eth1',  '10.100.3.2/30'),
    ('PE2', 'PE2-eth1', '10.100.4.1/30',  'P3',  'P3-eth0',  '10.100.4.2/30'),
    ('PE3', 'PE3-eth0', '10.100.5.1/30',  'P2',  'P2-eth1',  '10.100.5.2/30'),
    ('PE3', 'PE3-eth1', '10.100.6.1/30',  'P4',  'P4-eth0',  '10.100.6.2/30'),
    ('P1',  'P1-eth2',  '10.100.7.1/30',  'P2',  'P2-eth2',  '10.100.7.2/30'),
    ('P1',  'P1-eth3',  '10.100.8.1/30',  'P3',  'P3-eth1',  '10.100.8.2/30'),
    ('P1',  'P1-eth4',  '10.100.9.1/30',  'P4',  'P4-eth1',  '10.100.9.2/30'),
    ('P2',  'P2-eth3',  '10.100.10.1/30', 'P3',  'P3-eth2',  '10.100.10.2/30'),
    ('P2',  'P2-eth4',  '10.100.11.1/30', 'P4',  'P4-eth2',  '10.100.11.2/30'),
    ('P3',  'P3-eth3',  '10.100.12.1/30', 'P4',  'P4-eth3',  '10.100.12.2/30'),
]


# ================================================================
# SECTION 3 — Bootstrap (kernel modules + IPs only)
# ================================================================

def config_mpls_core(net):
    """
    Bootstrap MPLS infrastructure:
      1. Bật MPLS kernel modules trên mọi node
      2. Gán loopback IP (LSR-ID / OSPF router-id / LDP transport)
      3. Gán P2P IP theo P2P_LINKS

    KHÔNG cài static routes — OSPF sẽ phân phối underlay routing.
    KHÔNG cài MPLS ILM/LSP  — LDP sẽ tự cài vào kernel.
    Gọi hàm này TRƯỚC config_mpls_dynamic().
    """
    # 1. Kernel MPLS bootstrap
    for name in MPLS_NODES:
        n = net.get(name)
        n.cmd('sysctl -w net.ipv4.ip_forward=1')
        n.cmd('modprobe mpls_router')
        n.cmd('modprobe mpls_iptunnel')
        n.cmd('sysctl -w net.mpls.conf.lo.input=1')
        n.cmd('sysctl -w net.mpls.platform_labels=1048575')
        for intf in n.intfNames():
            if intf != 'lo':
                n.cmd(f'sysctl -w net.mpls.conf.{intf}.input=1')

    # 2. Loopback IPs (LSR-ID)
    for name, lo_ip in LOOPBACKS.items():
        net.get(name).cmd(f'ip addr add {lo_ip} dev lo')

    # 3. P2P IPs
    for nodeA, intfA, ipA, nodeB, intfB, ipB in P2P_LINKS:
        net.get(nodeA).cmd(f'ip addr flush dev {intfA}')
        net.get(nodeA).cmd(f'ip addr add {ipA} dev {intfA}')
        net.get(nodeB).cmd(f'ip addr flush dev {intfB}')
        net.get(nodeB).cmd(f'ip addr add {ipB} dev {intfB}')


# ================================================================
# SECTION 4 — Dynamic MPLS via FRR (OSPF + LDP)
# ================================================================

FRR_BASE = '/tmp/mpls_frr'


def _get_node_p2p_intfs(name):
    """Trả về list tên interface P2P của node (từ P2P_LINKS)."""
    intfs = []
    for nodeA, intfA, _, nodeB, intfB, _ in P2P_LINKS:
        if nodeA == name:
            intfs.append(intfA)
        elif nodeB == name:
            intfs.append(intfB)
    return intfs


def _frr_write_config(name):
    """
    Tạo frr.conf tích hợp cho một node.
    Config bao gồm:
      - OSPF area 0: quảng bá loopback /32 và tất cả P2P links
      - LDP: dùng loopback làm transport-address, chạy trên tất cả P2P interfaces
      - hello-interval 1s / dead-interval 4s để hội tụ nhanh
    """
    d = f'{FRR_BASE}/{name}'
    os.makedirs(d, exist_ok=True)
    # frr user cần đọc frr.conf → chmod 755 trên thư mục, 644 trên file
    os.chmod(d, 0o777)

    router_id = LOOPBACKS[name].split('/')[0]
    p2p_intfs = _get_node_p2p_intfs(name)

    # Interface sections
    intf_lines = 'interface lo\n ip ospf area 0.0.0.0\n!\n'
    for intf in p2p_intfs:
        intf_lines += (
            f'interface {intf}\n'
            f' mpls enable\n'
            f' ip ospf area 0.0.0.0\n'
            f' ip ospf hello-interval 1\n'
            f' ip ospf dead-interval 4\n'
            f'!\n'
        )

    # LDP interface entries
    ldp_intf_lines = ''
    for intf in p2p_intfs:
        ldp_intf_lines += f'  interface {intf}\n  !\n'

    frr_conf = (
        f'frr version 8\n'
        f'frr defaults traditional\n'
        f'hostname {name}\n'
        f'log file {d}/frr.log\n'
        f'!\n'
        f'{intf_lines}'
        f' router ospf\n'
        f' ospf router-id {router_id}\n'
        f' passive-interface lo\n'
        f' network 0.0.0.0/0 area 0.0.0.0\n'
        f' redistribute static\n'
        f'!\n'
        f'mpls ldp\n'
        f' router-id {router_id}\n'
        f' !\n'
        f' address-family ipv4\n'
        f'  discovery transport-address {router_id}\n'
        f'  !\n'
        f'{ldp_intf_lines}'
        f' !\n'
        f'!\n'
        f'line vty\n'
        f'!\n'
    )

    with open(f'{d}/frr.conf', 'w') as f:
        f.write(frr_conf)


def _frr_start_daemons(node, name):
    """
    Start zebra → ospfd → ldpd cho một node.
    Mỗi node có socket, PID file riêng để tránh xung đột trong Mininet.
    Daemons chạy trong network namespace của node (nhờ node.cmd()).

    Fix so với phiên bản cũ:
      - Dùng đường dẫn tuyệt đối (/usr/lib/frr/zebra) thay vì bare name
      - Dùng -u frr -g frr thay vì -u root -g root (tránh lỗi frrvty group)
      - Chờ zebra.sock xuất hiện trước khi start ospfd/ldpd
      - chmod 777 trên thư mục để frr user ghi được
    """
    d = f'{FRR_BASE}/{name}'
    sock = f'{d}/zebra.sock'

    # Tạo thư mục và cho phép frr user ghi vào
    os.makedirs(d, exist_ok=True)
    node.cmd(f'chmod 777 {d}')

    # Kill any stale daemons
    for daemon in ('zebra', 'ospfd', 'ldpd'):
        node.cmd(f'kill $(cat {d}/{daemon}.pid 2>/dev/null) 2>/dev/null')
    # Xóa socket cũ nếu còn
    node.cmd(f'rm -f {sock}')
    time.sleep(0.3)

    def start(daemon):
        bin_path = _find_frr_bin(daemon)
        cmd = (
            f'{bin_path} -d '
            f'-f {d}/frr.conf '
            f'-i {d}/{daemon}.pid '
            f'-z {sock} '
            f'-u frr -g frr '
            f'2>>{d}/err.log'
        )
        node.cmd(cmd)

    # Start zebra trước, chờ socket sẵn sàng (thay vì sleep cố định)
    start('zebra')
    sock_ready = False
    for _ in range(40):           # tối đa 12s (40 × 0.3s)
        result = node.cmd(f'test -S {sock} && echo READY')
        if 'READY' in result:
            sock_ready = True
            break
        time.sleep(0.3)

    if not sock_ready:
        info(f'*** [FRR] WARNING: zebra socket chưa sẵn cho {name}\n')
        info(f'***        Xem log: cat {d}/err.log\n')
        return

    start('ospfd')
    time.sleep(0.5)   # ospfd cần ít thời gian hơn zebra
    start('ldpd')


def config_mpls_dynamic(net):
    """
    Cài đặt MPLS động qua FRR (OSPF + LDP).

    Quy trình:
      1. Kiểm tra FRR binary có sẵn (fail fast nếu chưa cài)
      2. Viết frr.conf riêng cho mỗi node vào /tmp/mpls_frr/<name>/
      3. Start zebra + ospfd + ldpd trên mỗi node
         (chờ zebra.sock trước khi start ospfd/ldpd)
      4. Chờ OSPF hội tụ và LDP thiết lập sessions
      5. LDP tự cài MPLS ILM vào kernel

    Yêu cầu: FRR đã cài (sudo apt install frr) và ldpd, ospfd enabled.
    """
    # Bước 0: kiểm tra binary trước khi làm gì khác
    if not check_frr_installed():
        return

    info('*** [FRR] Writing per-node configs...\n')
    for name in MPLS_NODES:
        _frr_write_config(name)

    info('*** [FRR] Starting zebra + ospfd + ldpd on all nodes...\n')
    for name in MPLS_NODES:
        _frr_start_daemons(net.get(name), name)

    # Không cần sleep(2) nữa vì _frr_start_daemons đã poll zebra.sock
    # Thêm 1s nhỏ để ospfd/ldpd trên các node cuối kịp register với zebra
    time.sleep(1)

    info('*** [FRR] Waiting for OSPF + LDP convergence...\n')
    converged = _frr_wait_converge(net)
    if converged:
        info('*** [FRR] Dynamic MPLS ready. Bidirectional FRR active.\n')
    else:
        _frr_diagnose(net)


def _frr_diagnose(net):
    """In diagnostic info cho tất cả nodes khi hội tụ thất bại."""
    info('*** [FRR] === DIAGNOSTIC INFO ===\n')
    for name in MPLS_NODES:
        node = net.get(name)
        d = f'{FRR_BASE}/{name}'
        info(f'*** [{name}] --- daemons ---\n')
        info(node.cmd(f'ps aux | grep -E "zebra|ospfd|ldpd" | grep -v grep') + '\n')
        info(f'*** [{name}] --- err.log (tail 5) ---\n')
        info(node.cmd(f'tail -5 {d}/err.log 2>/dev/null || echo "(no err.log)"') + '\n')
        info(f'*** [{name}] --- ip route (ospf) ---\n')
        info(node.cmd('ip route show proto ospf') + '\n')
    info('*** [FRR] Hướng dẫn fix:\n')
    info('***   1. sudo apt install -y frr frr-pythontools\n')
    info('***   2. sudo sed -i \'s/ospfd=no/ospfd=yes/\' /etc/frr/daemons\n')
    info('***   3. sudo sed -i \'s/ldpd=no/ldpd=yes/\'  /etc/frr/daemons\n')
    info('***   4. Restart topology và chạy lại\n')
    info('*** [FRR] ===========================\n')


def _frr_wait_converge(net, timeout=90):
    """
    Chờ OSPF học routes và LDP cài MPLS labels vào kernel.
    Kiểm tra: PE1 có route OSPF đến PE2 + có MPLS route từ LDP.
    Timeout 90s để đủ thời gian cho 7 nodes hội tụ.
    """
    pe1 = net.get('PE1')
    start = time.time()
    last_log = start

    while time.time() - start < timeout:
        ospf_ok = '10.0.0.2' in pe1.cmd('ip route show 10.0.0.2/32')
        ldp_ok  = bool(pe1.cmd('ip -f mpls route show').strip())

        if ospf_ok and ldp_ok:
            elapsed = time.time() - start
            info(f'*** [FRR] Converged in {elapsed:.1f}s\n')
            return True

        # Log tiến trình mỗi 10s để dễ debug
        now = time.time()
        if now - last_log >= 10:
            elapsed = now - start
            status = []
            if not ospf_ok:
                status.append('OSPF route to 10.0.0.2 missing')
            if not ldp_ok:
                status.append('LDP labels missing')
            info(f'*** [FRR] Waiting {elapsed:.0f}s: {", ".join(status)}\n')
            last_log = now

        time.sleep(2)

    info(f'*** [FRR] Timeout after {timeout}s — OSPF={ospf_ok} LDP={ldp_ok}\n')
    return False


def cleanup_frr(net):
    """
    Kill tất cả FRR daemons trên các MPLS nodes.
    Gọi trước net.stop() để tránh zombie processes.
    """
    info('*** [FRR] Stopping daemons...\n')
    for name in MPLS_NODES:
        node = net.get(name)
        d = f'{FRR_BASE}/{name}'
        for daemon in ('ldpd', 'ospfd', 'zebra'):
            node.cmd(f'kill $(cat {d}/{daemon}.pid 2>/dev/null) 2>/dev/null')
    time.sleep(0.5)
    info('*** [FRR] Done.\n')


# ================================================================
# SECTION 5 — Metadata (extensibility helper)
# ================================================================

def get_topology_info():
    """
    Trả về thông tin topology dưới dạng dict.
    Labels không còn hardcode (LDP tự phân bổ động).
    Dùng để các script khác tham chiếu mà không cần hardcode.
    """
    return {
        'pe_nodes': ['PE1', 'PE2', 'PE3'],
        'p_nodes':  ['P1', 'P2', 'P3', 'P4'],
        'pe_ce_map': {
            'PE1': 'CE1',   # Branch 1 — Flat LAN   (300 Mbps)
            'PE2': 'CE2',   # Branch 2 — 3-Tier      (600 Mbps)
            'PE3': 'CE3',   # Branch 3 — Spine-Leaf  (1 Gbps)
        },
        'pe_lo_ips': {
            'PE1': '10.0.0.1',
            'PE2': '10.0.0.2',
            'PE3': '10.0.0.3',
        },
        'p_lo_ips': {
            'P1': '10.0.0.11',
            'P2': '10.0.0.12',
            'P3': '10.0.0.13',
            'P4': '10.0.0.14',
        },
        # Labels không còn cố định — LDP tự phân bổ và có thể thay đổi mỗi lần chạy.
        # Dùng lệnh sau để xem labels hiện tại:
        #   mininet> PE1 ip -f mpls route show
        #   mininet> PE1 vtysh -c "show mpls ldp binding"  (cần telnet 127.0.0.1 2612)
        'label_note': 'Dynamic via LDP — use "ip -f mpls route show" to inspect',
    }
