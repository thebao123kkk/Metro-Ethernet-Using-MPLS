# Đồ Án Cuối Kỳ – Thiết Kế Mạng

## Chủ đề: Mạng Metro Ethernet MPLS Đa Chi Nhánh

> Xây dựng hạ tầng mạng Metro Ethernet tích hợp MPLS (Multi-Protocol Label Switching) kết nối ba chi nhánh doanh nghiệp với các kiến trúc mạng nội bộ khác nhau, triển khai giao thức định tuyến động OSPF + LDP và kiểm thử hiệu năng đường truyền liên chi nhánh.

---

## Thông Tin Tác Giả

| Thông tin      | Chi tiết              |
|----------------|-----------------------|
| **Họ và tên**  | Tiêu Thế Bảo          |
| **MSSV**       | 52300180              |
| **Môn học**    | Thiết Kế Mạng         |
| **Năm học**    | 2025 – 2026           |

---

## Kiến Trúc Tổng Quan

```
       ┌──────────────────────────────────────────────┐
       │           MPLS Backbone (P1/P2/P3/P4)        │
       │     OSPF + LDP động – FRRouting daemon        │
       └────────┬──────────────┬──────────────┬────────┘
                │              │              │
          PE1 (500Mbps)  PE2 (1Gbps)  PE3 (2Gbps)
                │              │              │
               CE1            CE2            CE3
                │              │              │
         ┌──────┴──┐    ┌──────┴──┐    ┌─────┴──────┐
         │ Branch 1│    │Branch 2 │    │  Branch 3  │
         │  Flat   │    │ 3-Tier  │    │ Spine-Leaf │
         │  LAN    │    │  LAN    │    │    DC      │
         └─────────┘    └─────────┘    └────────────┘
```

### Chi Nhánh 1 – Flat LAN (`branch1_flat/`)
- Kiến trúc phẳng: 1 CE Router (CE1) + 1 Access Switch (SW1) + 3 PC
- Dải địa chỉ: `10.1.1.0/24` | Băng thông WAN: 300 Mbps
- Thiết bị: `CE1`, `SW1`, `PC1`, `PC2`, `PC3`

### Chi Nhánh 2 – 3-Tier LAN (`branch2_tier3/`)
- Kiến trúc 3 tầng: Core → Distribution → Access
- VLAN 10/20/30 với dải `10.2.10-30.0/24` | Băng thông WAN: 600 Mbps
- Thiết bị: `CE2`, `CORE1/2`, `DIST1/2`, `ACC1/2/3`, `A1H1–A3H2`

### Chi Nhánh 3 – Spine-Leaf DC (`branch3_spineleaf/`)
- Kiến trúc Data Center: 2 Spine + 3 Leaf + server hosts
- VXLAN overlay | Dải `10.3.100.0/24` | Băng thông WAN: 1 Gbps
- Thiết bị: `CE3`, `SP1/SP2`, `LF1/LF2/LF3`, `LS1S1–LS3S2`

### MPLS Core (`utils/`)
- **Provider nodes**: P1, P2, P3, P4 (mesh topology)
- **Provider Edge nodes**: PE1, PE2, PE3
- Giao thức: OSPF (IS-IS type 2) + LDP (FRRouting)
- Fallback: static IP routing nếu LDP chưa hội tụ

---

## Cấu Trúc Thư Mục

```
52300180/
├── README.md                    # Tài liệu này
├── 52300180.pdf                 # Báo cáo đồ án
├── 52300180_slide.pdf           # Slide thuyết trình
└── 52300180_source/
    ├── metro_mpls_topo.py       # Entry point – khởi động toàn bộ mạng
    ├── branch1_flat/
    │   └── flat.py              # Topology Flat LAN (Branch 1)
    ├── branch2_tier3/
    │   └── tier3.py             # Topology 3-Tier (Branch 2)
    ├── branch3_spineleaf/
    │   └── spineLeaf.py         # Topology Spine-Leaf DC (Branch 3)
    └── utils/
        ├── mpls_core.py         # MPLS core: P/PE nodes, OSPF+LDP
        └── performance_tool.py  # Công cụ đo hiệu năng (ping, iperf3)
```

---

## Yêu Cầu Hệ Thống

| Thành phần   | Phiên bản tối thiểu |
|--------------|---------------------|
| OS           | Ubuntu 20.04+ / Debian 11+ |
| Python       | 3.8+                |
| Mininet      | 2.3.0+              |
| FRRouting    | 8.x+                |
| Open vSwitch | 2.13+               |
| iperf3       | 3.x                 |

### Cài đặt phụ thuộc (Ubuntu/Debian)

```bash
# Mininet
sudo apt update
sudo apt install -y mininet python3 python3-pip iperf3

# FRRouting (OSPF + LDP)
curl -s https://deb.frrouting.org/frr/keys.gpg | sudo tee /usr/share/keyrings/frrouting.gpg > /dev/null
echo "deb [signed-by=/usr/share/keyrings/frrouting.gpg] https://deb.frrouting.org/frr $(lsb_release -s -c) frr-stable" | \
  sudo tee /etc/apt/sources.list.d/frr.list
sudo apt update && sudo apt install -y frr frr-pythontools

# Bật daemon LDP và OSPF
sudo sed -i 's/^ldpd=no/ldpd=yes/' /etc/frr/daemons
sudo sed -i 's/^ospfd=no/ospfd=yes/' /etc/frr/daemons
sudo systemctl restart frr

# Module MPLS kernel
sudo modprobe mpls_router
sudo modprobe mpls_iptunnel
```

---

## Hướng Dẫn Chạy

### 1. Khởi động mạng

```bash
cd 52300180_source/
sudo python3 metro_mpls_topo.py
```

Quá trình khởi động sẽ lần lượt thực hiện:
1. Tạo topology (Branch 1, 2, 3 + MPLS core)
2. Cấu hình IP cho tất cả node
3. Chờ STP hội tụ (~15 giây)
4. Khởi động OSPF + LDP (chờ tối đa 90 giây)
5. Cấu hình routing CE ↔ PE
6. Mở **Mininet CLI** sẵn sàng kiểm thử

---

### 2. Kiểm thử kết nối (trong Mininet CLI)

#### Ping nội bộ chi nhánh

```
mininet> PC1 ping -c 4 PC2                  # Branch 1 (Flat)
mininet> A1H1 ping -c 4 A1H2               # Branch 2 (3-Tier nội bộ VLAN)
mininet> A1H1 ping -c 4 A2H1               # Branch 2 (xuyên Distribution)
mininet> LS1S1 ping -c 4 LS2S1             # Branch 3 (Spine-Leaf nội bộ)
```

#### Ping liên chi nhánh (qua MPLS Backbone)

```
mininet> PC1 ping -c 4 10.2.10.1           # Branch 1 → Branch 2
mininet> PC1 ping -c 4 10.3.100.1          # Branch 1 → Branch 3 (DC)
mininet> A1H1 ping -c 4 10.3.100.1         # Branch 2 → Branch 3
mininet> LS1S1 ping -c 4 10.1.1.1          # Branch 3 → Branch 1
mininet> LS1S1 ping -c 4 10.2.10.1         # Branch 3 → Branch 2
```

---

### 3. Kiểm thử hiệu năng

#### Sử dụng lệnh tắt `tool` (tích hợp trong CLI)

```
mininet> tool                       # Chạy với mặc định: 20 ping, 5 giây iperf
mininet> tool 30 10                 # 30 ping, 10 giây iperf
```

Kết quả sẽ hiển thị:
- **Latency (ms)**: ping giữa tất cả cặp host
- **Throughput (Mbps)**: iperf3 TCP/UDP giữa các chi nhánh

#### Chạy GUI kiểm thử (tùy chọn)

Mở terminal thứ hai, chạy song song với Mininet:

```bash
sudo python3 performance_gui.py
```

---

### 4. Lệnh debug

```
mininet> PE1 ip route show                  # Bảng định tuyến PE1
mininet> PE1 ip route show 10.3.100.0/24   # Kiểm tra route đến Branch 3
mininet> CE1 ip route show                  # Bảng định tuyến CE1
mininet> P1 ip route show                   # Bảng định tuyến P node
mininet> PE1 vtysh -c "show mpls ldp neighbor"   # Trạng thái LDP
mininet> PE1 vtysh -c "show ip ospf neighbor"    # Trạng thái OSPF
mininet> PC1 traceroute 10.3.100.1          # Trace đường đi liên chi nhánh
```

---

### 5. Thoát và dọn dẹp

```
mininet> exit
```

Chương trình sẽ tự động dừng FRR daemon và xóa tài nguyên Mininet.  
Nếu cần dọn dẹp thủ công:

```bash
sudo mn -c
sudo pkill -f frr
```

---

## Sơ Đồ Địa Chỉ IP

| Segment             | Subnet           | Ghi chú                     |
|---------------------|------------------|-----------------------------|
| Branch 1 Flat LAN   | `10.1.1.0/24`    | GW: CE1 `10.1.1.254`        |
| Branch 2 VLAN 10    | `10.2.10.0/24`   | GW: CORE1 `10.2.10.254`     |
| Branch 2 VLAN 20    | `10.2.20.0/24`   | GW: CORE1 `10.2.20.254`     |
| Branch 2 VLAN 30    | `10.2.30.0/24`   | GW: CORE1 `10.2.30.254`     |
| Branch 3 DC Servers | `10.3.100.0/24`  | GW: Leaf anycast `10.3.100.254` |
| CE1 ↔ PE1 WAN P2P   | `172.16.1.0/30`  | 300 Mbps                    |
| CE2 ↔ PE2 WAN P2P   | `172.16.2.0/30`  | 600 Mbps                    |
| CE3 ↔ PE3 WAN P2P   | `172.16.3.0/30`  | 1 Gbps                      |
| PE Loopbacks        | `10.0.0.1–3/32`  | OSPF Router-ID              |
| MPLS Core P2P       | `10.100.x.0/30`  | P–PE, P–P links             |

---

## Lưu Ý Quan Trọng

> **OSPF + LDP hội tụ cần thời gian (~30–90 giây).** Nếu ping liên chi nhánh thất bại ngay sau khi khởi động, hãy đợi thêm 15–20 giây rồi thử lại. Chạy lệnh kiểm tra trạng thái LDP/OSPF bằng `vtysh` nếu cần.

> **Yêu cầu quyền root**: Mininet phải chạy với `sudo` do cần tạo network namespace và cấu hình OVS.

> **Module MPLS kernel** phải được load trước khi chạy. Nếu chưa load, script sẽ tự động thực hiện (`modprobe mpls_router mpls_iptunnel`).
