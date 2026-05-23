def add_flat_topology(topo):
    """
    Branch 1: Flat LAN
    1 CE (CE1), 1 Access Switch (SW1), 3 PCs
    Dải IP: 10.1.1.0/24
    """
    # Create CE1 Router (hoạt động như L3 router)
    ce1 = topo.addHost('CE1', ip='10.1.1.254/24')

    # Create Switch (OVS, failMode='standalone' được set ở run.py / main topo)
    sw1 = topo.addSwitch('SW1')

    # Create PCs — cùng subnet, default route trỏ về CE1
    pc1 = topo.addHost('PC1', ip='10.1.1.1/24', defaultRoute='via 10.1.1.254')
    pc2 = topo.addHost('PC2', ip='10.1.1.2/24', defaultRoute='via 10.1.1.254')
    pc3 = topo.addHost('PC3', ip='10.1.1.3/24', defaultRoute='via 10.1.1.254')

    # Links nội bộ 500 Mbps
    topo.addLink(pc1, sw1, bw=500)
    topo.addLink(pc2, sw1, bw=500)
    topo.addLink(pc3, sw1, bw=500)
    topo.addLink(sw1, ce1, bw=500)

    return ce1

def config_flat_nodes(net):
    """
    Post-build configuration for Flat LAN:
    - Bật ip_forward trên CE1
    - Xóa default route tự sinh của Mininet (10.0.0.0/8) trên host
    """
    ce1 = net.get('CE1')
    ce1.cmd('sysctl -w net.ipv4.ip_forward=1')
    # Xóa route 10.0.0.0/8 mặc định Mininet có thể thêm vào
    ce1.cmd('ip route del 10.0.0.0/8 2>/dev/null || true')

    # Đảm bảo các PC có đúng default route (Mininet đôi khi gán sai khi nhiều interface)
    for pc_name, gw in [('PC1','10.1.1.254'), ('PC2','10.1.1.254'), ('PC3','10.1.1.254')]:
        pc = net.get(pc_name)
        pc.cmd('ip route del default 2>/dev/null || true')
        pc.cmd(f'ip route add default via {gw}')
