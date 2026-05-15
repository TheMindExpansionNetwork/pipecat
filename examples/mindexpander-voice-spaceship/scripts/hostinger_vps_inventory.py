#!/usr/bin/env python3
"""Tiny Hostinger VPS helper for the Voice Spaceship.

Reads HOSTINGER_API_TOKEN from the environment and prints sanitized VPS inventory.
Use it before SSH deployment to confirm the target VPS id/hostname.
"""
from __future__ import annotations

import json
import os
import urllib.request

TOKEN = os.environ.get("HOSTINGER_API_TOKEN")
if not TOKEN:
    raise SystemExit("HOSTINGER_API_TOKEN is required")
req = urllib.request.Request(
    "https://developers.hostinger.com/api/vps/v1/virtual-machines",
    headers={"Authorization": f"Bearer {TOKEN}", "User-Agent": "MindExpanderVoiceSpaceship/0.1"},
)
with urllib.request.urlopen(req, timeout=30) as resp:
    data = json.load(resp)
items = data if isinstance(data, list) else data.get("data", []) if isinstance(data, dict) else []
print(json.dumps([
    {k: vm.get(k) for k in ["id", "hostname", "state", "status", "ip", "ip_address"] if k in vm}
    for vm in items
    if isinstance(vm, dict)
], indent=2))
