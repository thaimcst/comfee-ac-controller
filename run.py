#!/usr/bin/env python3
"""
Local launcher for Comfee (Midea) AC Controller Web App.
Binds to 0.0.0.0 so phones and computers on the same Wi-Fi can open it.
"""
from __future__ import annotations

import os
import socket
import uvicorn


def get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    lan_ip = get_lan_ip()
    print("=" * 60)
    print("  Comfee AC Controller — Điều khiển máy lạnh nội bộ")
    print(f"  Máy tính này : http://localhost:{port}")
    print(f"  Điện thoại   : http://{lan_ip}:{port}  (cùng Wi-Fi)")
    print("=" * 60)
    uvicorn.run("app.main:app", host=host, port=port, reload=False)
