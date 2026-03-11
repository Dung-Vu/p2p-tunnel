# P2P Tunnel — NAT Hole Punching

🔗 Kết nối trực tiếp 2 máy tính qua internet, KHÔNG cần VPS!

## Cách hoạt động

```
Máy A ───UDP───┐         ┌───UDP─── Máy B
                ▼         ▼
            [Relay Server]
                │         │
                ▼         ▼
         Trao đổi IP:Port
                │         │
                ▼         ▼
Máy A ◄════════ P2P trực tiếp ════════► Máy B
```

1. **Relay Server** chạy trên máy có IP public (hoặc port forward)
2. Cả 2 máy đăng ký với Relay
3. Relay gửi IP:Port của nhau
4. 2 máy tự punch NAT và kết nối P2P

## Cài đặt

```bash
pip install pystun3
```

## Sử dụng

### 1. Chạy Relay Server (máy có IP public)

```bash
python relay_server.py --port 9000
```

### 2. Chạy Client trên máy A

```bash
python peer_client.py --relay YOUR_PUBLIC_IP:9000 --name "MayA"
```

### 3. Chạy Client trên máy B

```bash
python peer_client.py --relay YOUR_PUBLIC_IP:9000 --name "MayB"
```

### 4. Kết nối và truyền file

```bash
> list                    # Xem peers online
> connect <peer_id>       # Kết nối tới peer
> send C:\path\to\file    # Gửi file
> msg Hello!              # Gửi tin nhắn
> status                  # Xem trạng thái
> quit                    # Thoát
```

## Yêu cầu NAT Type

| Máy A | Máy B | Thành công? |
|-------|-------|-------------|
| Full Cone | Full Cone | ✅ 99% |
| Full Cone | Restricted | ✅ 90% |
| Full Cone | Symmetric | ⚠️ 30% |
| Symmetric | Symmetric | ❌ <10% |

## Kiểm tra NAT Type

```python
python -c "import stun; print(stun.get_ip_info())"
```

## File Structure

```
p2p-tunnel/
├── relay_server.py    # Chạy trên VPS/máy có IP public
├── peer_client.py     # Chạy trên mỗi máy
├── requirements.txt
└── README.md
```
