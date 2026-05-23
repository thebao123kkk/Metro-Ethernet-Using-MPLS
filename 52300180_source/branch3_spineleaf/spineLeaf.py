"""
Branch 3: Spine-Leaf Data Center với VXLAN Overlay

Kiến trúc:
  ┌────────────────────────── Underlay L3 (IP/ECMP) ──────────────────────┐
  │  CE3 ──── SP1 (Spine1) ════════════════════ SP2 (Spine2) ──── CE3    │
  │             ╠══ LF1 (Leaf/VTEP) ══╣           ╠══ LF1 ══╣            │
  │             ╠══ LF2 (Leaf/VTEP) ══╣           ╠══ LF2 ══╣            │
  │             ╚══ LF3 (Leaf/VTEP) ══╝           ╚══ LF3 ══╝            │
  └────────────────────────────────────────────────────────────────────────┘
  ┌─────────────────── Overlay VXLAN VNI 100 (L2 flat) ────────────────────┐
  │  [br0+vxlan100]━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━[br0+vxlan100]       │
  │   LF1-br0: LS1S1, LS1S2          LF2-br0: LS2S1, LS2S2               │
  │                           LF3-br0: LS3S1, LS3S2                       │
  └────────────────────────────────────────────────────────────────────────┘

Underlay IPs (P2P /30):
  CE3-SP1  : 10.3.99.1/30  ↔ 10.3.99.2/30
  CE3-SP2  : 10.3.99.5/30  ↔ 10.3.99.6/30
  SP1-LF1  : 10.3.1.1/30   ↔ 10.3.1.2/30
  SP1-LF2  : 10.3.2.1/30   ↔ 10.3.2.2/30
  SP1-LF3  : 10.3.3.1/30   ↔ 10.3.3.2/30
  SP2-LF1  : 10.3.4.1/30   ↔ 10.3.4.2/30
  SP2-LF2  : 10.3.5.1/30   ↔ 10.3.5.2/30
  SP2-LF3  : 10.3.6.1/30   ↔ 10.3.6.2/30

VTEP Loopback IPs (dùng làm VXLAN tunnel endpoint):
  LF1: 10.3.200.1/32  LF2: 10.3.200.2/32  LF3: 10.3.200.3/32

Overlay Subnet (VNI 100, L2 flat): 10.3.100.0/24
  GW: 10.3.100.254 (trên br0 của LF1 - centralized gateway)
  LS1S1:10.3.100.1  LS1S2:10.3.100.2
  LS2S1:10.3.100.3  LS2S2:10.3.100.4
  LS3S1:10.3.100.5  LS3S2:10.3.100.6
"""


def add_spine_leaf_topology(topo):
    """
    Khai báo nodes và links.
    Interface order (quyết định ethX index, theo thứ tự addLink):
      SP1: eth0→CE3, eth1→LF1, eth2→LF2, eth3→LF3
      SP2: eth0→CE3, eth1→LF1, eth2→LF2, eth3→LF3
      LF1: eth0→SP1, eth1→SP2, eth2→LS1S1, eth3→LS1S2
      LF2: eth0→SP1, eth1→SP2, eth2→LS2S1, eth3→LS2S2
      LF3: eth0→SP1, eth1→SP2, eth2→LS3S1, eth3→LS3S2
      CE3: eth0→SP1, eth1→SP2
    """
    # ── WAN Border Router ─────────────────────────────────────────────────
    ce3 = topo.addHost('CE3', ip='0/8')

    # ── Spine Layer: L3 routers (no STP, pure IP forwarding + ECMP) ───────
    spine1 = topo.addHost('SP1', ip='0/8')
    spine2 = topo.addHost('SP2', ip='0/8')

    # ── Leaf Layer: VTEP nodes (Linux bridge + VXLAN overlay) ─────────────
    leaf1 = topo.addHost('LF1', ip='0/8')
    leaf2 = topo.addHost('LF2', ip='0/8')
    leaf3 = topo.addHost('LF3', ip='0/8')

    # ── Links CE3 → Spine (1 Gbps WAN uplink) ─────────────────────────────
    topo.addLink(ce3, spine1, bw=1000)   # CE3-eth0, SP1-eth0
    topo.addLink(ce3, spine2, bw=1000)   # CE3-eth1, SP2-eth0

    # ── Links Spine ↔ Leaf — full mesh (5 Gbps underlay) ──────────────────
    topo.addLink(spine1, leaf1, bw=5000)  # SP1-eth1, LF1-eth0
    topo.addLink(spine1, leaf2, bw=5000)  # SP1-eth2, LF2-eth0
    topo.addLink(spine1, leaf3, bw=5000)  # SP1-eth3, LF3-eth0
    topo.addLink(spine2, leaf1, bw=5000)  # SP2-eth1, LF1-eth1
    topo.addLink(spine2, leaf2, bw=5000)  # SP2-eth2, LF2-eth1
    topo.addLink(spine2, leaf3, bw=5000)  # SP2-eth3, LF3-eth1

    # ── Links Server → Leaf (1 Gbps L2 access) ────────────────────────────
    # Servers nằm trong overlay subnet 10.3.100.0/24, gateway = br0 trên LF1
    srv = 1
    for li, leaf in enumerate([leaf1, leaf2, leaf3], start=1):
        for si in range(1, 3):
            h = topo.addHost(
                f'LS{li}S{si}',
                ip=f'10.3.100.{srv}/24',
                defaultRoute='via 10.3.100.254'
            )
            topo.addLink(h, leaf, bw=1000)
            srv += 1

    return ce3


def config_spineleaf_nodes(net):
    """
    Post-build configuration:
    1. Gán IP underlay (P2P /30) cho Spine và Leaf uplinks
    2. Thêm VTEP loopback IP cho mỗi Leaf
    3. Cài đặt static routing + ECMP (underlay)
    4. Tạo Linux bridge (br0) + VXLAN VNI 100 trên từng Leaf
    5. Thêm static FDB để VXLAN flood BUM traffic tới các remote VTEP
    6. Gán gateway IP 10.3.100.254 lên br0 của LF1 (centralized GW)
    """
    ce3 = net.get('CE3')
    sp1 = net.get('SP1')
    sp2 = net.get('SP2')
    lf1 = net.get('LF1')
    lf2 = net.get('LF2')
    lf3 = net.get('LF3')

    # ── Bật ip_forward + ECMP hash L4 ─────────────────────────────────────
    for n in [ce3, sp1, sp2, lf1, lf2, lf3]:
        n.cmd('sysctl -w net.ipv4.ip_forward=1')
        n.cmd('sysctl -w net.ipv4.fib_multipath_hash_policy=1')
        n.cmd('ip route del default 2>/dev/null || true')

    # ── UNDERLAY: Gán IP P2P ───────────────────────────────────────────────
    # CE3
    ce3.cmd('ip addr flush dev CE3-eth0; ip addr add 10.3.99.1/30 dev CE3-eth0')
    ce3.cmd('ip addr flush dev CE3-eth1; ip addr add 10.3.99.5/30 dev CE3-eth1')

    # SP1: eth0→CE3, eth1→LF1, eth2→LF2, eth3→LF3
    sp1.cmd('ip addr flush dev SP1-eth0; ip addr add 10.3.99.2/30  dev SP1-eth0')
    sp1.cmd('ip addr flush dev SP1-eth1; ip addr add 10.3.1.1/30   dev SP1-eth1')
    sp1.cmd('ip addr flush dev SP1-eth2; ip addr add 10.3.2.1/30   dev SP1-eth2')
    sp1.cmd('ip addr flush dev SP1-eth3; ip addr add 10.3.3.1/30   dev SP1-eth3')

    # SP2: eth0→CE3, eth1→LF1, eth2→LF2, eth3→LF3
    sp2.cmd('ip addr flush dev SP2-eth0; ip addr add 10.3.99.6/30  dev SP2-eth0')
    sp2.cmd('ip addr flush dev SP2-eth1; ip addr add 10.3.4.1/30   dev SP2-eth1')
    sp2.cmd('ip addr flush dev SP2-eth2; ip addr add 10.3.5.1/30   dev SP2-eth2')
    sp2.cmd('ip addr flush dev SP2-eth3; ip addr add 10.3.6.1/30   dev SP2-eth3')

    # LF1: eth0→SP1, eth1→SP2  (eth2/eth3 = server access → không gán IP, vào bridge)
    lf1.cmd('ip addr flush dev LF1-eth0; ip addr add 10.3.1.2/30   dev LF1-eth0')
    lf1.cmd('ip addr flush dev LF1-eth1; ip addr add 10.3.4.2/30   dev LF1-eth1')

    # LF2
    lf2.cmd('ip addr flush dev LF2-eth0; ip addr add 10.3.2.2/30   dev LF2-eth0')
    lf2.cmd('ip addr flush dev LF2-eth1; ip addr add 10.3.5.2/30   dev LF2-eth1')

    # LF3
    lf3.cmd('ip addr flush dev LF3-eth0; ip addr add 10.3.3.2/30   dev LF3-eth0')
    lf3.cmd('ip addr flush dev LF3-eth1; ip addr add 10.3.6.2/30   dev LF3-eth1')

    # ── VTEP Loopback IPs (dùng làm VXLAN tunnel source) ──────────────────
    lf1.cmd('ip addr add 10.3.200.1/32 dev lo')
    lf2.cmd('ip addr add 10.3.200.2/32 dev lo')
    lf3.cmd('ip addr add 10.3.200.3/32 dev lo')

    # ── UNDERLAY ROUTING ───────────────────────────────────────────────────
    # CE3: tới server subnet — SP1 primary (metric 10), SP2 backup (metric 20)
    # Chỉ dùng SP1 trong normal operation; SP2 tự động kích hoạt khi SP1 down
    ce3.cmd('ip route add 10.3.100.0/24 via 10.3.99.2 metric 10')   # SP1 primary
    ce3.cmd('ip route add 10.3.100.0/24 via 10.3.99.6 metric 20')   # SP2 backup
    # CE3 default route: cần thiết để CE3 forward ICMP reply về các Leaf underlay IPs
    # (SP1 có cross-routes + Leaf P2P routes → CE3 chỉ cần vào được Spine là đủ)
    ce3.cmd('ip route add default via 10.3.99.2 metric 10')          # SP1 primary
    ce3.cmd('ip route add default via 10.3.99.6 metric 20')          # SP2 backup

    # SP1: VTEP routes + route server subnet (ECMP anycast đến mọi Leaf)
    #      + cross-routes cho P2P subnet của SP2
    #      (Leaf dùng ECMP → gói có thể qua bất kỳ Spine → Spine phải biết hết)
    sp1.cmd('ip route add 10.3.200.1/32 via 10.3.1.2')   # LF1 VTEP
    sp1.cmd('ip route add 10.3.200.2/32 via 10.3.2.2')   # LF2 VTEP
    sp1.cmd('ip route add 10.3.200.3/32 via 10.3.3.2')   # LF3 VTEP
    # Server subnet: ECMP đến cả 3 Leaf (mỗi Leaf có anycast GW)
    sp1.cmd('ip route add 10.3.100.0/24 '
            'nexthop via 10.3.1.2 weight 1 '
            'nexthop via 10.3.2.2 weight 1 '
            'nexthop via 10.3.3.2 weight 1')
    # Cross-routes: SP1 biết P2P subnet phía SP2 (để forward reply đúng)
    sp1.cmd('ip route add 10.3.4.0/30 via 10.3.1.2')    # SP2↔LF1 via LF1
    sp1.cmd('ip route add 10.3.5.0/30 via 10.3.2.2')    # SP2↔LF2 via LF2
    sp1.cmd('ip route add 10.3.6.0/30 via 10.3.3.2')    # SP2↔LF3 via LF3
    sp1.cmd('ip route add default via 10.3.99.1')

    # SP2: tương tự SP1, reverse
    sp2.cmd('ip route add 10.3.200.1/32 via 10.3.4.2')
    sp2.cmd('ip route add 10.3.200.2/32 via 10.3.5.2')
    sp2.cmd('ip route add 10.3.200.3/32 via 10.3.6.2')
    sp2.cmd('ip route add 10.3.100.0/24 '
            'nexthop via 10.3.4.2 weight 1 '
            'nexthop via 10.3.5.2 weight 1 '
            'nexthop via 10.3.6.2 weight 1')
    # Cross-routes: SP2 biết P2P subnet phía SP1
    sp2.cmd('ip route add 10.3.1.0/30 via 10.3.4.2')    # SP1↔LF1 via LF1
    sp2.cmd('ip route add 10.3.2.0/30 via 10.3.5.2')    # SP1↔LF2 via LF2
    sp2.cmd('ip route add 10.3.3.0/30 via 10.3.6.2')    # SP1↔LF3 via LF3
    sp2.cmd('ip route add default via 10.3.99.5')

    # LF → Spine: SP1 primary (metric 10), SP2 backup (metric 20)
    # Normal traffic luôn đi qua SP1; nếu SP1 down → kernel tự chuyển sang SP2
    lf1.cmd('ip route add default via 10.3.1.1 dev LF1-eth0 metric 10')  # SP1 primary
    lf1.cmd('ip route add default via 10.3.4.1 dev LF1-eth1 metric 20')  # SP2 backup
    lf2.cmd('ip route add default via 10.3.2.1 dev LF2-eth0 metric 10')
    lf2.cmd('ip route add default via 10.3.5.1 dev LF2-eth1 metric 20')
    lf3.cmd('ip route add default via 10.3.3.1 dev LF3-eth0 metric 10')
    lf3.cmd('ip route add default via 10.3.6.1 dev LF3-eth1 metric 20')
    #
    # Note: SP1 và SP2 đều có đầy đủ routing table (Leaf/VTEP/cross-routes)
    # → SP2 sẵn sàng xử lý traffic ngay khi SP1 fail (không cần config lại)
    # → Gọi failover_to_sp2(net) để simulate failover


    # ── OVERLAY: Tạo Linux bridge + VXLAN VNI 100 trên từng Leaf ──────────
    #
    # Mô hình overlay:
    #   br0 ─┬─ eth2 (server 1, L2 access port)
    #         ├─ eth3 (server 2, L2 access port)
    #         └─ vxlan100 (VXLAN trunk, nối tới các VTEP remote)
    #
    vtep_cfg = [
        # (lf_node, vtep_ip, srv_if1,    srv_if2,    remote_vteps)
        (lf1, '10.3.200.1', 'LF1-eth2', 'LF1-eth3', ['10.3.200.2', '10.3.200.3']),
        (lf2, '10.3.200.2', 'LF2-eth2', 'LF2-eth3', ['10.3.200.1', '10.3.200.3']),
        (lf3, '10.3.200.3', 'LF3-eth2', 'LF3-eth3', ['10.3.200.1', '10.3.200.2']),
    ]

    for lf, vtep_ip, sif1, sif2, remotes in vtep_cfg:
        # 1) Flush server-facing interfaces (không cần IP - sẽ vào L2 bridge)
        lf.cmd(f'ip addr flush dev {sif1}')
        lf.cmd(f'ip addr flush dev {sif2}')

        # 2) Tạo Linux bridge
        lf.cmd('ip link add br0 type bridge')
        lf.cmd('ip link set br0 up')
        lf.cmd('sysctl -w net.ipv4.conf.br0.proxy_arp=1')

        # 3) Gán server-facing interfaces vào bridge (L2 access ports)
        lf.cmd(f'ip link set {sif1} master br0')
        lf.cmd(f'ip link set {sif2} master br0')

        # 4) Tạo VXLAN interface (VNI 100, UDP 4789, source = VTEP loopback)
        lf.cmd(f'ip link add vxlan100 type vxlan id 100 dstport 4789 '
               f'local {vtep_ip}')
        lf.cmd('ip link set vxlan100 up')

        # 5) Gán VXLAN vào bridge (trunk port)
        lf.cmd('ip link set vxlan100 master br0')

        # 6) Static FDB: BUM flood tới các remote VTEP
        #    (00:00:00:00:00:00 = wildcard — flood unknown/broadcast)
        for remote in remotes:
            lf.cmd(f'bridge fdb append 00:00:00:00:00:00 '
                   f'dev vxlan100 dst {remote}')

    # ── Gateway: Unique primary IP per Leaf + Shared GW IP as secondary ─────
    #
    # TẠI SAO ANYCAST MAC (cùng 1 MAC) KHÔNG HOẠT ĐỘNG:
    #   - LF1 ARP cho LS2S1 (src MAC = anycast_MAC)
    #   - LS2S1 sends ARP REPLY unicast đến dst=anycast_MAC
    #   - LF2's Linux bridge thấy dst MAC = MAC của chính mình (anycast_MAC)
    #     → ABSORB ngay, không forward qua VXLAN về LF1
    #   → LF1 không nhận ARP reply → ping cross-leaf fail
    #
    # GIẢI PHÁP: Unique MAC (auto) + Unique primary IP per Leaf
    #   LF1-br0: primary=10.3.100.11/24  secondary=10.3.100.254/24
    #   LF2-br0: primary=10.3.100.12/24  secondary=10.3.100.254/24
    #   LF3-br0: primary=10.3.100.13/24  secondary=10.3.100.254/24
    #
    # Lợi ích:
    #   - Mỗi Leaf có MAC riêng → ARP reply unicast về ĐÚNG Leaf (FDB routing)
    #   - 10.3.100.254 là secondary → server dùng làm GW, Leaf local trả lời ARP
    #   - Khi LF1 ping LS2S1: src=10.3.100.11, reply về .11 → chỉ LF1 có → OK
    #
    ANYCAST_GW = '10.3.100.254'

    leaf_overlay = [
        (lf1, '10.3.100.11'),   # LF1 unique overlay management IP
        (lf2, '10.3.100.12'),   # LF2 unique overlay management IP
        (lf3, '10.3.100.13'),   # LF3 unique overlay management IP
    ]

    for lf, leaf_ip in leaf_overlay:
        # Primary: unique IP riêng từng Leaf
        # → khi Leaf này ping (src=leaf_ip), reply chỉ về đúng Leaf này
        lf.cmd(f'ip addr add {leaf_ip}/24 dev br0')
        # Secondary: shared GW IP cho servers
        # → server ARP .254 → Leaf LOCAL có IP này → trả lời ngay (không qua VXLAN)
        lf.cmd(f'ip addr add {ANYCAST_GW}/24 dev br0')
        # proxy_arp: Leaf trả lời ARP cho hosts remote (cross-leaf) bằng MAC của mình
        lf.cmd('sysctl -w net.ipv4.conf.br0.proxy_arp=1')
        # KHÔNG dùng arp_ignore=1 (sẽ chặn proxy_arp hoạt động)

    # CE3 route đến server subnet: SP1 primary, SP2 backup (metric-based)
    ce3.cmd('ip route del 10.3.100.0/24 2>/dev/null || true')
    ce3.cmd('ip route add 10.3.100.0/24 via 10.3.99.2 metric 10')   # SP1 primary
    ce3.cmd('ip route add 10.3.100.0/24 via 10.3.99.6 metric 20')   # SP2 backup

    # ── Sửa default route các server ──────────────────────────────────────
    for li in range(1, 4):
        for si in range(1, 3):
            h = net.get(f'LS{li}S{si}')
            h.cmd('ip route del default 2>/dev/null || true')
            h.cmd(f'ip route add default via {ANYCAST_GW}')



def failover_to_sp2(net):
    """
    Giả lập SP1 fail → SP2 tự động kích hoạt làm primary.

    Trong normal operation:
      Leaf default: via SP1 metric 10  (active)
                    via SP2 metric 20  (standby, không dùng)
      CE3 route:    via SP1 metric 10  (active)
                    via SP2 metric 20  (standby)

    Sau failover (hàm này chạy):
      - Xóa metric-10 route (SP1 path) → SP2's metric-20 route trở thành best
      - Traffic tự động chuyển sang SP2 (Linux kernel chọn route metric thấp nhất)
      - SP2 đã có đầy đủ routing table → không cần config gì thêm

    Dùng trong Mininet CLI:
      mininet> py failover_to_sp2(net)
      mininet> LF1 ping -c 3 10.3.99.5   # verify đi qua SP2
    """
    from mininet.log import info

    info("*** [FAILOVER] Removing SP1 primary routes (metric 10)...\n")

    # Leaf nodes: xóa route qua SP1 (metric 10), giữ route qua SP2 (metric 20)
    sp_failover = [
        ('LF1', '10.3.1.1', 'LF1-eth0'),
        ('LF2', '10.3.2.1', 'LF2-eth0'),
        ('LF3', '10.3.3.1', 'LF3-eth0'),
    ]
    for lf_name, sp1_nh, sp1_dev in sp_failover:
        lf = net.get(lf_name)
        lf.cmd(f'ip route del default via {sp1_nh} dev {sp1_dev} metric 10 '
               '2>/dev/null || true')
        info(f"    {lf_name}: removed SP1 primary, SP2 backup now active\n")

    # CE3: xóa route qua SP1 (metric 10) — cả server subnet lẫn default
    ce3 = net.get('CE3')
    ce3.cmd('ip route del 10.3.100.0/24 via 10.3.99.2 metric 10 2>/dev/null || true')
    ce3.cmd('ip route del default      via 10.3.99.2 metric 10 2>/dev/null || true')
    info("    CE3: removed SP1 primary routes (server+default), SP2 backup now active\n")

    info("*** [FAILOVER] SP2 is now PRIMARY. Verify:\n")
    info("    mininet> LF1 ip route show default\n")
    info("    mininet> LF1 ping -c 3 10.3.99.5  (SP2 eth0 IP)\n")
    info("    mininet> LS1S1 ping -c 3 10.3.100.6\n")


def restore_sp1(net):
    """
    Khôi phục SP1 làm primary sau khi failover (simulate SP1 recovery).
    """
    from mininet.log import info

    info("*** [RESTORE] Re-adding SP1 primary routes (metric 10)...\n")

    restore_cfg = [
        ('LF1', '10.3.1.1', 'LF1-eth0'),
        ('LF2', '10.3.2.1', 'LF2-eth0'),
        ('LF3', '10.3.3.1', 'LF3-eth0'),
    ]
    for lf_name, sp1_nh, sp1_dev in restore_cfg:
        lf = net.get(lf_name)
        lf.cmd(f'ip route add default via {sp1_nh} dev {sp1_dev} metric 10 '
               '2>/dev/null || true')
        info(f"    {lf_name}: SP1 primary restored\n")

    ce3 = net.get('CE3')
    ce3.cmd('ip route add 10.3.100.0/24 via 10.3.99.2 metric 10 2>/dev/null || true')
    ce3.cmd('ip route add default      via 10.3.99.2 metric 10 2>/dev/null || true')
    info("    CE3: SP1 primary routes (server+default) restored\n")
    info("*** [RESTORE] SP1 is PRIMARY again.\n")
