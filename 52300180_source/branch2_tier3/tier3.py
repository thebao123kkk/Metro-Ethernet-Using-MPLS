def add_tier3_topology(topo):
    """
    Branch 2: 3-Tier Architecture
    ┌─────────────────────────────────────────────────────────┐
    │  CE2 (WAN) ──── CORE1 (primary L3) ═══ CORE2 (backup)  │
    │                   ╠══════╦══════╣    ╔══════╦══════╗    │
    │                 DIST1         DIST2                      │
    │                  ╠═══╦═══╣  ╔═══╦═══╗                   │
    │                ACC1  ACC2  ACC3                          │
    │                 │     │     │                            │
    │               3host 3host 3host                          │
    └─────────────────────────────────────────────────────────┘

    Dải IP:
      CORE1 ↔ CORE2 (inter-core):  10.2.0.0/30
      CORE1 ↔ CE2   (WAN uplink):  10.2.99.0/30
      CORE2 ↔ CE2   (WAN backup):  10.2.99.4/30
      VLAN10 (ACC1): 10.2.10.0/24  GW=10.2.10.254 (CORE1 primary / CORE2 backup)
      VLAN20 (ACC2): 10.2.20.0/24  GW=10.2.20.254
      VLAN30 (ACC3): 10.2.30.0/24  GW=10.2.30.254
    """
    # ── WAN Router ───────────────────────────────────────────────────────
    ce2 = topo.addHost('CE2', ip='0/8')   # IP gán trong config

    # ── Core Layer (Linux router, đóng vai trò L3 gateway + STP root) ───
    core1 = topo.addHost('CORE1', ip='0/8')  # Primary: giữ virtual gateway IP
    core2 = topo.addHost('CORE2', ip='0/8')  # Backup:  standby gateway

    # ── Distribution Layer (OVS switch L2) ───────────────────────────────
    dist1 = topo.addSwitch('DIST1')
    dist2 = topo.addSwitch('DIST2')

    # ── Access Layer (OVS switch L2) ─────────────────────────────────────
    acc1 = topo.addSwitch('ACC1')
    acc2 = topo.addSwitch('ACC2')
    acc3 = topo.addSwitch('ACC3')

    # ── Links (thứ tự quyết định ethX index) ─────────────────────────────
    # CORE1: eth0→CORE2, eth1→DIST1, eth2→DIST2, eth3→CE2
    topo.addLink(core1, core2, bw=2000)   # inter-core link (2Gbps)
    topo.addLink(core1, dist1, bw=2000)
    topo.addLink(core1, dist2, bw=2000)
    topo.addLink(core1, ce2,   bw=1000)

    # CORE2: eth0→CORE1*, eth1→DIST1, eth2→DIST2, eth3→CE2
    topo.addLink(core2, dist1, bw=2000)
    topo.addLink(core2, dist2, bw=2000)
    topo.addLink(core2, ce2,   bw=1000)

    # DIST ↔ Access dual-homed (1Gbps)
    topo.addLink(dist1, acc1, bw=1000)
    topo.addLink(dist2, acc1, bw=1000)
    topo.addLink(dist1, acc2, bw=1000)
    topo.addLink(dist2, acc2, bw=1000)
    topo.addLink(dist1, acc3, bw=1000)
    topo.addLink(dist2, acc3, bw=1000)

    # ── Hosts: A{vlan_idx}H{host_idx} ────────────────────────────────────
    for i, acc in enumerate([acc1, acc2, acc3]):
        base = f'10.2.{10*(i+1)}'       # 10.2.10, 10.2.20, 10.2.30
        gw   = f'{base}.254'            # virtual gateway (giữ bởi CORE1)
        for j in range(1, 4):
            h = topo.addHost(f'A{i+1}H{j}',
                             ip=f'{base}.{j}/24',
                             defaultRoute=f'via {gw}')
            topo.addLink(h, acc, bw=1000)

    return ce2


def config_tier3_nodes(net):
    """
    Post-build configuration cho 3-Tier:

    CORE1 (primary):
      - Giữ virtual gateway IP của 3 VLAN (10.2.X.254) trên LAN interface
      - Priority STP thấp nhất → là Root Bridge
      - Route default qua CE2
      - Proxy ARP bật để trả lời ARP từ cả 2 DIST

    CORE2 (backup):
      - Giữ sẵn cùng gateway IP nhưng bị disable (ip addr add ... noprefixroute)
      - Khi CORE1 fail: chạy failover_to_core2(net) để activate
      - Priority STP cao hơn CORE1 → là Secondary Root

    CE2 (WAN):
      - Uplink P2P tới PE2 (MPLS)
      - NAT hoặc forward giữa LAN và WAN
    """
    core1 = net.get('CORE1')
    core2 = net.get('CORE2')
    ce2   = net.get('CE2')

    # ── Bật ip_forward ────────────────────────────────────────────────────
    for n in [core1, core2, ce2]:
        n.cmd('sysctl -w net.ipv4.ip_forward=1')
        n.cmd('ip route del default 2>/dev/null || true')

    # ── CORE1: Primary L3 Gateway ─────────────────────────────────────────
    # Interface mapping (theo thứ tự addLink):
    #   eth0 → CORE2 (inter-core)
    #   eth1 → DIST1 (LAN primary)
    #   eth2 → DIST2 (LAN secondary)
    #   eth3 → CE2   (WAN uplink)
    core1.cmd('ip addr flush dev CORE1-eth0; ip addr add 10.2.0.1/30 dev CORE1-eth0')
    core1.cmd('ip addr flush dev CORE1-eth3; ip addr add 10.2.99.1/30 dev CORE1-eth3')

    # Gateway IP cho 3 VLAN (SVI giả lập) — gán trên cả eth1 và eth2 (2 DIST)
    for intf in ['CORE1-eth1', 'CORE1-eth2']:
        core1.cmd(f'ip addr flush dev {intf}')
        core1.cmd(f'ip addr add 10.2.10.254/24 dev {intf}')
        core1.cmd(f'ip addr add 10.2.20.254/24 dev {intf}')
        core1.cmd(f'ip addr add 10.2.30.254/24 dev {intf}')
        # Proxy ARP: trả lời ARP thay cho host ở subnet khác
        intf_raw = intf.split('-')[1]  # eth1, eth2
        core1.cmd(f'sysctl -w net.ipv4.conf.{intf_raw}.proxy_arp=1')

    # Default route qua CE2
    core1.cmd('ip route add default via 10.2.99.2')

    # ── CORE2: Backup L3 Gateway (Standby) ───────────────────────────────
    # Interface mapping:
    #   eth0 → CORE1 (inter-core, từ phía CORE2)
    #   eth1 → DIST1
    #   eth2 → DIST2
    #   eth3 → CE2
    core2.cmd('ip addr flush dev CORE2-eth0; ip addr add 10.2.0.2/30 dev CORE2-eth0')
    core2.cmd('ip addr flush dev CORE2-eth3; ip addr add 10.2.99.5/30 dev CORE2-eth3')

    # Standby: gateway IP được add nhưng tắt ARP reply (danh nghĩa "standby")
    # Khi failover: gọi failover_to_core2(net)
    for intf in ['CORE2-eth1', 'CORE2-eth2']:
        core2.cmd(f'ip addr flush dev {intf}')
        core2.cmd(f'ip addr add 10.2.10.253/24 dev {intf}')  # real IP backup
        core2.cmd(f'ip addr add 10.2.20.253/24 dev {intf}')
        core2.cmd(f'ip addr add 10.2.30.253/24 dev {intf}')

    # Route backup: biết các VLAN subnet qua CORE1 (peer)
    core2.cmd('ip route add 10.2.10.0/24 via 10.2.0.1')
    core2.cmd('ip route add 10.2.20.0/24 via 10.2.0.1')
    core2.cmd('ip route add 10.2.30.0/24 via 10.2.0.1')
    core2.cmd('ip route add default via 10.2.99.6')  # backup WAN qua CE2

    # ── CE2: WAN router ────────────────────────────────────────────────────
    # eth0 → CORE1, eth1 → CORE2
    ce2.cmd('ip addr flush dev CE2-eth0; ip addr add 10.2.99.2/30 dev CE2-eth0')
    ce2.cmd('ip addr flush dev CE2-eth1; ip addr add 10.2.99.6/30 dev CE2-eth1')
    # Routes về các VLAN nội bộ (phục vụ routing từ WAN về LAN)
    ce2.cmd('ip route add 10.2.10.0/24 via 10.2.99.1')  # qua CORE1 primary
    ce2.cmd('ip route add 10.2.20.0/24 via 10.2.99.1')
    ce2.cmd('ip route add 10.2.30.0/24 via 10.2.99.1')

    # ── STP: DIST và ACC switches ─────────────────────────────────────────
    # CORE1/CORE2 là Linux host → không cần STP
    # DIST1 làm secondary root (primary root = CORE1 phía trên)
    for sw in ['DIST1','DIST2','ACC1','ACC2','ACC3']:
        net.get(sw).cmd(f'ovs-vsctl set bridge {sw} stp_enable=true')
    net.get('DIST1').cmd('ovs-vsctl set bridge DIST1 other_config:stp-priority=4096')
    net.get('DIST2').cmd('ovs-vsctl set bridge DIST2 other_config:stp-priority=8192')

    # ── Sửa default route hosts ───────────────────────────────────────────
    for i in range(1, 4):
        base = f'10.2.{10*i}'
        gw   = f'{base}.254'   # trỏ về CORE1 primary
        for j in range(1, 4):
            h = net.get(f'A{i}H{j}')
            h.cmd('ip route del default 2>/dev/null || true')
            h.cmd(f'ip route add default via {gw}')


def failover_to_core2(net):
    """
    Mô phỏng failover CORE1 → CORE2 (giả lập HSRP/VRRP active switchover).
    Gọi từ Mininet CLI: py failover_to_core2(net)

    Bước thực hiện:
      1. Xóa gateway IP khỏi CORE1 (simulate CORE1 down)
      2. Gán gateway IP (.254) vào CORE2
      3. Gửi Gratuitous ARP để cập nhật ARP cache các host
    """
    from mininet.log import info
    core1 = net.get('CORE1')
    core2 = net.get('CORE2')

    info("*** [FAILOVER] Removing gateway IPs from CORE1...\n")
    for intf in ['CORE1-eth1', 'CORE1-eth2']:
        core1.cmd(f'ip addr del 10.2.10.254/24 dev {intf} 2>/dev/null || true')
        core1.cmd(f'ip addr del 10.2.20.254/24 dev {intf} 2>/dev/null || true')
        core1.cmd(f'ip addr del 10.2.30.254/24 dev {intf} 2>/dev/null || true')

    info("*** [FAILOVER] Activating gateway IPs on CORE2...\n")
    for intf in ['CORE2-eth1', 'CORE2-eth2']:
        core2.cmd(f'ip addr add 10.2.10.254/24 dev {intf} 2>/dev/null || true')
        core2.cmd(f'ip addr add 10.2.20.254/24 dev {intf} 2>/dev/null || true')
        core2.cmd(f'ip addr add 10.2.30.254/24 dev {intf} 2>/dev/null || true')
        intf_raw = intf.split('-')[1]
        core2.cmd(f'sysctl -w net.ipv4.conf.{intf_raw}.proxy_arp=1')

    # Gratuitous ARP để các host cập nhật ARP cache ngay
    info("*** [FAILOVER] Sending Gratuitous ARP from CORE2...\n")
    for vlan_gw in ['10.2.10.254', '10.2.20.254', '10.2.30.254']:
        core2.cmd(f'arping -c 3 -A -I CORE2-eth1 {vlan_gw} &')

    # Cập nhật routes trên CORE2 (không cần qua CORE1 nữa)
    core2.cmd('ip route del 10.2.10.0/24 2>/dev/null || true')
    core2.cmd('ip route del 10.2.20.0/24 2>/dev/null || true')
    core2.cmd('ip route del 10.2.30.0/24 2>/dev/null || true')
    core2.cmd('ip route add default via 10.2.99.6')

    info("*** [FAILOVER] CORE2 is now PRIMARY gateway.\n")
