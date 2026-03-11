# Remote Access Tunnel

🔒 Điều khiển máy từ xa qua WebSocket — tương thích Cloudflare Tunnel.

## Tính năng

- ✅ **Remote Shell** — chạy lệnh từ xa, nhận output real-time
- ✅ **File Transfer** — upload/download file
- ✅ **File Manager** — list, tạo, xoá file/thư mục
- ✅ **System Info** — CPU, RAM, Disk, OS
- ✅ **Bảo mật** — HMAC-SHA256 challenge-response auth
- ✅ **Rate Limiting** — chặn brute force (5 lần sai → ban 10 phút)
- ✅ **Cloudflare Tunnel** — hoạt động qua WSS, không cần mở port

## Kiến trúc

```
Remote Machine                              Your Machine
     │                                           │
     │  wss://mobile.bonstu.site                 │
     └──► Cloudflare Tunnel ──────────────►  tunnel_server.py (:9000)
              (TLS encrypted)                     │
                                                  ├── Remote Shell
                                                  ├── File Transfer
                                                  └── System Info
```

## Cài đặt

```bash
pip install -r requirements.txt
```

## Sử dụng

### 1. Chạy Server (máy cần điều khiển)

```bash
python tunnel_server.py --port 9000 --secret "your_secret_key_here"
```

Tuỳ chọn:
- `--bind 0.0.0.0` — bind address (default: 0.0.0.0)
- `--log server.log` — ghi log ra file

### 2. Chạy Client (máy remote)

**Local (test):**
```bash
python tunnel_client.py --url ws://localhost:9000 --secret "your_secret_key_here"
```

**Qua Cloudflare Tunnel:**
```bash
python tunnel_client.py --url wss://mobile.bonstu.site --secret "your_secret_key_here"
```

### 3. Commands

| Command | Mô tả |
|---------|--------|
| `!<cmd>` hoặc `shell <cmd>` | Chạy lệnh trên remote |
| `ls [path]` | List thư mục |
| `cd <path>` | Đổi thư mục |
| `download <remote> [local]` | Tải file về |
| `upload <local> <remote>` | Upload file lên |
| `rm <path>` | Xoá file/thư mục |
| `mkdir <path>` | Tạo thư mục |
| `sysinfo` | Thông tin hệ thống |
| `ping` | Đo latency |
| `help` | Xem help |
| `exit` | Thoát |

> **Tip:** Gõ bất kỳ lệnh nào không phải command ở trên → tự động chạy như shell command.

## Setup Cloudflare Tunnel

### Bước 1: Cài cloudflared
- Download: https://github.com/cloudflare/cloudflared/releases
- Tải `cloudflared-windows-amd64.exe` → đổi tên thành `cloudflared.exe`
- Thêm vào PATH

### Bước 2: Login
```bash
cloudflared tunnel login
```

### Bước 3: Tạo tunnel
```bash
cloudflared tunnel create bonario-tunnel
```

### Bước 4: Route DNS
```bash
cloudflared tunnel route dns bonario-tunnel mobile.bonstu.site
```

### Bước 5: Config
File: `~/.cloudflared/config.yml`
```yaml
tunnel: TUNNEL_ID_HERE
credentials-file: C:\Users\YOURNAME\.cloudflared\TUNNEL_ID.json

ingress:
  - hostname: mobile.bonstu.site
    service: http://localhost:9000
  - service: http_status:404
```

### Bước 6: Chạy tunnel
```bash
cloudflared tunnel run bonario-tunnel
```

## Bảo mật

| Biện pháp | Chi tiết |
|-----------|----------|
| Authentication | HMAC-SHA256 challenge-response |
| Rate Limiting | 5 lần sai → ban IP 10 phút |
| Session Token | Hết hạn sau 24 giờ |
| Transport | WSS (TLS 1.3) qua Cloudflare |
| Audit Log | Log mọi connection + command |

## File Structure

```
p2p-tunnel/
├── tunnel_server.py    # Server — chạy trên máy cần điều khiển
├── tunnel_client.py    # Client — chạy từ máy remote
├── requirements.txt
└── README.md
```
