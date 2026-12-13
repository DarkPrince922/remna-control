#!/usr/bin/env python3
"""Remna Control HTTP and terminal backends."""
from __future__ import annotations

import json
import os
import base64
import codecs
import hashlib
import html
import asyncio
import http.client
import io
import ipaddress
import urllib.parse
import secrets
import socket
import ssl
import sqlite3
import threading
import time
import re
import sys
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import paramiko
import panel_auth
from websockets.asyncio.server import serve as websocket_serve
from urllib.parse import urlparse
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

ROOT = Path(__file__).resolve().parent
DB = Path(os.getenv("DB_PATH", str(ROOT / "data.sqlite3")))
DB.parent.mkdir(parents=True, exist_ok=True)
TERMINAL_TOKENS = {}
TERMINAL_TOKENS_LOCK = threading.Lock()
WEBSOCKET_PORT = int(os.getenv("WEBSOCKET_PORT", "8766"))
STATIC_ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/select-ui.js": ("select-ui.js", "text/javascript; charset=utf-8"),
    "/theme-init.js": ("theme-init.js", "text/javascript; charset=utf-8"),
    "/vendor/icons/favicon.svg": ("vendor/icons/favicon.svg", "image/svg+xml"),
    "/vendor/icons/sprite.svg": ("vendor/icons/sprite.svg", "image/svg+xml"),
    "/vendor/xterm/xterm.css": ("vendor/xterm/xterm.css", "text/css; charset=utf-8"),
    "/vendor/xterm/xterm.js": ("vendor/xterm/xterm.js", "text/javascript; charset=utf-8"),
    "/vendor/xterm/addon-fit.js": ("vendor/xterm/addon-fit.js", "text/javascript; charset=utf-8"),
}
PUBLIC_ASSETS = {"/style.css", "/theme-init.js", "/vendor/icons/favicon.svg", "/vendor/icons/sprite.svg"}
LOCAL_HTTP_HOSTS = ("127.0.0.1", "localhost")
APP_SETTINGS = {}
APP_SETTINGS_LOCK = threading.Lock()
PANEL_SETTING_KEYS = ("REMNAWAVE_URL", "REMNAWAVE_TOKEN", "EGAMES_COOKIE", "CHEBURCHECK_TOKEN", "CLOUDFLARE_API_TOKEN", "VPN_INTERFACE")
CODEX_OAUTH_LOCK = threading.Lock()
CODEX_OAUTH_PENDING = None
CODEX_OAUTH_RESULT = {"status": "idle"}
CODEX_CALLBACK_SERVER = None
CODEX_REDIRECT_URI = "http://127.0.0.1:1455/auth/callback"
CODEX_HOST_ID = None


def cipher():
    key = os.getenv("APP_SECRET_KEY", "")
    if not key:
        raise RuntimeError("APP_SECRET_KEY is required; see README.md")
    return Fernet(key.encode())


def active_vpn_interface():
    interface = os.getenv("VPN_INTERFACE", "dpvpn0").strip()
    if not interface:
        return None
    try:
        socket.if_nametoindex(interface)
        state_file = Path("/sys/class/net") / interface / "operstate"
        if state_file.exists() and state_file.read_text().strip() == "down":
            return None
        return interface
    except OSError:
        return None


def routed_socket(host, port, timeout=7):
    """Use the configured TUN device while it exists; otherwise use OS routing."""
    last_error = None
    try:
        loopback_target = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback_target = host.lower() == "localhost"
    for family, socktype, proto, _, sockaddr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        sock = socket.socket(family, socktype, proto)
        try:
            sock.settimeout(timeout)
            interface = None if loopback_target else active_vpn_interface()
            if interface:
                # Bind to the VPN device so per-destination bypass rules cannot leak this traffic.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b"\0")
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last_error = exc
            sock.close()
    if last_error:
        raise last_error
    raise OSError("Не удалось разрешить адрес сервера")


class RoutedHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = routed_socket(self.host, self.port, self.timeout)
        if self._tunnel_host:
            self._tunnel()


class RoutedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        sock = routed_socket(self.host, self.port, self.timeout)
        if self._tunnel_host:
            self.sock = sock
            self._tunnel()
            sock = self.sock
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def remnawave_request(method, api_path, payload=None):
    """Proxy a narrowly allowlisted Remnawave API request through the VPN route."""
    base = os.getenv("REMNAWAVE_URL", "").rstrip("/")
    token = os.getenv("REMNAWAVE_TOKEN", "")
    cookie = os.getenv("EGAMES_COOKIE", "")
    if not base or not token:
        raise ValueError("Не настроены REMNAWAVE_URL и REMNAWAVE_TOKEN в .env")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("REMNAWAVE_URL должен быть http(s) URL")
    private_read = method == "GET" and api_path == "/keygen"
    metadata_read = method == "GET" and api_path == "/system/metadata"
    squads_read = method == "GET" and re.fullmatch(r"/internal-squads(?:/[a-fA-F0-9-]{36})?", api_path)
    squads_write = method == "PATCH" and api_path == "/internal-squads"
    objects = re.fullmatch(r"/(?:nodes|hosts|config-profiles)(?:/[a-fA-F0-9-]{1,64}(?:/actions/(?:enable|disable|restart))?)?", api_path)
    if not (private_read or metadata_read or squads_read or squads_write or objects):
        raise ValueError("Этот маршрут Remnawave не разрешён")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    target = parsed.path.rstrip("/") + "/api" + api_path
    connection_type = RoutedHTTPSConnection if parsed.scheme == "https" else RoutedHTTPConnection
    kwargs = {"context": ssl.create_default_context()} if parsed.scheme == "https" else {}
    conn = connection_type(parsed.hostname, parsed.port, timeout=15, **kwargs)
    try:
        conn.request(method, target, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read(2_000_000)
        content_type = response.getheader("Content-Type", "")
        if not raw:
            data = None
        elif "json" in content_type:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = {"message": raw[:4000].decode("utf-8", "replace")}
        else:
            data = {"message": raw[:4000].decode("utf-8", "replace")}
        return response.status, data
    finally:
        conn.close()


def normalize_cloudflare_token(value):
    if not isinstance(value, str):
        raise ValueError("Введи Cloudflare API-токен")
    token = re.sub(r"^Bearer[ \t]+", "", value.strip(), flags=re.IGNORECASE)
    if not token or len(token) > 4096 or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise ValueError("Вставь значение API-токена из Cloudflare")
    return token


def cloudflare_request(method, api_path, query=None, payload=None, *, token=None):
    """Call the fixed Cloudflare API host through the selected TUN interface."""
    if token is None:
        token = APP_SETTINGS.get("CLOUDFLARE_API_TOKEN", "")
    if not token:
        raise ValueError("Сначала сохрани Cloudflare API-токен в разделе «Подключения»")
    if not re.fullmatch(r"/zones(?:/[a-fA-F0-9]{32}(?:/dns_records(?:/[a-fA-F0-9]{32})?)?)?", api_path):
        raise ValueError("Этот маршрут Cloudflare API не разрешён")
    target = "/client/v4" + api_path
    if query:
        target += "?" + urllib.parse.urlencode(query)
    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    conn = RoutedHTTPSConnection("api.cloudflare.com", 443, timeout=20, context=ssl.create_default_context())
    try:
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        conn.request(method, target, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read(2_000_000)
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = {}
        if response.status >= 300 or not isinstance(data, dict) or not data.get("success", False):
            errors = data.get("errors", []) if isinstance(data, dict) else []
            message = "; ".join(str(item.get("message", "")) for item in errors if isinstance(item, dict)).replace(token, "[скрыто]")
            message = message[:250]
            if response.status in (401, 403):
                detail = "Проверь значение токена, Zone → Zone → Read и доступ к нужной зоне."
                message = f"{message}. {detail}" if message else detail
            raise RuntimeError(f"Cloudflare HTTP {response.status}: {message or 'проверь API Token и его права'}")
        return data
    finally:
        conn.close()


def cloudflare_list_zones(*, token=None):
    zones = []
    for page in range(1, 21):
        data = cloudflare_request("GET", "/zones", {"page": page, "per_page": 50}, token=token)
        for item in data.get("result", []):
            zones.append({"id": item.get("id", ""), "name": item.get("name", ""), "status": item.get("status", "")})
        info = data.get("result_info", {})
        if page >= int(info.get("total_pages", page)) or not data.get("result"):
            break
    return zones


def cloudflare_list_dns_records(zone_id, name=None):
    if not re.fullmatch(r"[a-fA-F0-9]{32}", str(zone_id)):
        raise ValueError("Некорректный Cloudflare zone_id")
    records = []
    for page in range(1, 21):
        query = {"page": page, "per_page": 100}
        if name:
            query["name"] = name
        data = cloudflare_request("GET", f"/zones/{zone_id}/dns_records", query)
        for item in data.get("result", []):
            records.append({k: item.get(k) for k in ("id", "type", "name", "content", "ttl", "proxied", "comment")})
        info = data.get("result_info", {})
        if page >= int(info.get("total_pages", page)) or not data.get("result"):
            break
    return records


def cloudflare_plan_a_record(zone_id, name, address, ttl=1):
    if not re.fullmatch(r"[a-fA-F0-9]{32}", str(zone_id)):
        raise ValueError("Некорректный Cloudflare zone_id")
    address = str(ipaddress.IPv4Address(str(address).strip()))
    ttl = int(ttl)
    if ttl != 1 and not 60 <= ttl <= 86400:
        raise ValueError("TTL должен быть Auto (1) или от 60 до 86400 секунд")
    name = str(name).strip().rstrip(".").lower()
    if not name or len(name) > 253 or any(not part or len(part) > 63 for part in name.split(".")):
        raise ValueError("Некорректное DNS-имя")
    try:
        name = ".".join(part.encode("idna").decode("ascii") for part in name.split("."))
    except UnicodeError as exc:
        raise ValueError("Некорректное IDN имя") from exc
    zones = [zone for zone in cloudflare_list_zones() if zone["id"].lower() == str(zone_id).lower()]
    if not zones:
        raise ValueError("Токен не видит указанную DNS-зону")
    zone_name = zones[0]["name"].lower()
    if name != zone_name and not name.endswith("." + zone_name):
        raise ValueError(f"DNS-имя должно находиться внутри зоны {zone_name}")
    existing = cloudflare_list_dns_records(zone_id, name)
    conflicts = [record for record in existing if record["name"].lower() == name and record["type"] != "A"]
    if conflicts:
        raise ValueError(f"Для {name} уже существует запись типа {conflicts[0]['type']}; она не будет заменена")
    matches = [record for record in existing if record["name"].lower() == name and record["type"] == "A"]
    if len(matches) > 1:
        raise ValueError(f"Для {name} найдено несколько A-записей; сначала нужно разобрать конфликт вручную")
    match = matches[0] if matches else None
    return {"zone_id": str(zone_id), "zone_name": zone_name, "name": name, "ipv4": address, "ttl": ttl,
            "operation": "update" if match else "create", "record_id": match.get("id") if match else None,
            "previous_ipv4": match.get("content") if match else None, "proxied": False}


def cloudflare_upsert_a_record(zone_id, name, address, ttl=1, expected=None):
    plan = cloudflare_plan_a_record(zone_id, name, address, ttl)
    if expected and any(plan.get(key) != expected.get(key) for key in ("operation", "record_id", "previous_ipv4")):
        raise RuntimeError("DNS-запись изменилась после подтверждения; перечитай её и создай новое действие")
    payload = {"type": "A", "name": plan["name"], "content": plan["ipv4"], "ttl": plan["ttl"], "proxied": False}
    if plan["operation"] == "update":
        data = cloudflare_request("PATCH", f"/zones/{zone_id}/dns_records/{plan['record_id']}", payload=payload)
        operation = "updated"
    else:
        data = cloudflare_request("POST", f"/zones/{zone_id}/dns_records", payload=payload)
        operation = "created"
    item = data.get("result", {})
    return {"operation": operation, **{k: item.get(k) for k in ("id", "type", "name", "content", "ttl", "proxied")}}


def remnawave_api_path(local_path):
    """Translate local CRUD URLs to supported Remnawave v2 API paths."""
    match = re.fullmatch(r"/api/remnawave/(nodes|hosts|config-profiles)(?:/([a-fA-F0-9-]{1,64}(?:/actions/(?:enable|disable|restart))?))?", local_path)
    if not match:
        return None
    resource, item_id = match.groups()
    return "/" + resource.replace("config-profiles", "config-profiles") + ("/" + item_id if item_id else "")


def cheburcheck_check(target, *, run_probes=True):
    """Look up an IP and, when configured, stream remote Cheburcheck probe results."""
    address = str(ipaddress.ip_address(str(target).strip()))
    base = "https://cheburcheck.ru/api/v1"
    check_path = "/check?" + urllib.parse.urlencode({"target": address})
    conn = RoutedHTTPSConnection("cheburcheck.ru", 443, timeout=20, context=ssl.create_default_context())
    try:
        conn.request("GET", base.replace("https://cheburcheck.ru", "") + check_path, headers={"Accept": "application/json"})
        response = conn.getresponse()
        raw = response.read(1_000_000)
        if response.status >= 300:
            raise RuntimeError(f"Cheburcheck /check вернул HTTP {response.status}")
        check_data = json.loads(raw)
    finally:
        conn.close()
    result = {
        "target": address,
        "blocked_by_lists": bool(check_data.get("blocked")),
        "blocked_subnets": check_data.get("blocked_subnets") or [],
        "rkn_domain": check_data.get("rkn_domain"),
        "geo": check_data.get("geo") or {},
        "asn_info": check_data.get("asn_info") or {},
        "probe_results": [],
        "probe_status": "token_required",
    }
    token = os.getenv("CHEBURCHECK_TOKEN", "").strip()
    check_id = check_data.get("id")
    if not run_probes or not token or not check_id:
        return result

    probe_path = "/api/v1/probe/" + urllib.parse.quote(str(check_id), safe="")
    conn = RoutedHTTPSConnection("cheburcheck.ru", 443, timeout=90, context=ssl.create_default_context())
    try:
        conn.request("GET", probe_path, headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"})
        response = conn.getresponse()
        if response.status >= 300:
            detail = response.read(4000).decode("utf-8", "replace")
            raise RuntimeError(f"Cheburcheck /probe вернул HTTP {response.status}: {detail[:300]}")
        if conn.sock:
            conn.sock.settimeout(90)
        event_name = "message"
        data_lines = []
        probes = []
        while True:
            line = response.readline(256_000)
            if not line:
                break
            line = line.decode("utf-8", "replace").rstrip("\r\n")
            if not line:
                if event_name == "result" and data_lines:
                    try:
                        payload = json.loads("\n".join(data_lines))
                        probes.append({
                            "region": payload.get("region"), "provider": payload.get("provider"),
                            "asn": payload.get("asn"), "verdicts": payload.get("verdicts") or [],
                            "cached": bool(payload.get("cached")), "dpi_hop": payload.get("dpi_hop"),
                            "target_hop": payload.get("target_hop"),
                        })
                    except json.JSONDecodeError:
                        pass
                if event_name == "done":
                    break
                event_name, data_lines = "message", []
            elif line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        result["probe_results"] = probes
        result["probe_status"] = "done" if probes else "no_results"
        result["probe_count"] = len(probes)
        result["tspu_block_count"] = sum("tspu_block" in probe["verdicts"] for probe in probes)
    finally:
        conn.close()
    return result


def load_env() -> None:
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS servers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL, address TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'node',
        ssh_port INTEGER NOT NULL DEFAULT 22, ssh_user TEXT NOT NULL DEFAULT '',
        ssh_password_enc TEXT NOT NULL DEFAULT '', ssh_host_key TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
        ssh_auth_method TEXT NOT NULL DEFAULT 'password', ssh_private_key_enc TEXT NOT NULL DEFAULT '',
        ssh_key_passphrase_enc TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, server_id INTEGER NOT NULL,
        command TEXT NOT NULL, exit_code INTEGER, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS app_settings (
        key TEXT PRIMARY KEY, value_enc TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ai_connections (
        id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, label TEXT NOT NULL,
        base_url TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', config_enc TEXT NOT NULL,
        models_json TEXT NOT NULL DEFAULT '[]', models_loaded_at TEXT, models_error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection_columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_connections)")}
    for column, definition in (("models_json", "TEXT NOT NULL DEFAULT '[]'"),
                               ("models_loaded_at", "TEXT"), ("models_error", "TEXT NOT NULL DEFAULT ''")):
        if column not in connection_columns:
            conn.execute(f"ALTER TABLE ai_connections ADD COLUMN {column} {definition}")
    conn.execute("""CREATE TABLE IF NOT EXISTS agent_chats (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS agent_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL DEFAULT 'codex',
        prompt TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued', output TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '', thread_id TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS agent_approvals (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, action TEXT NOT NULL,
        summary TEXT NOT NULL, payload_enc TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
        result_enc TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS provisioning_plans (
        id INTEGER PRIMARY KEY AUTOINCREMENT, server_id INTEGER NOT NULL, domain TEXT NOT NULL,
        inputs TEXT NOT NULL, plan TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(server_id, domain)
    )""")
    task_columns = {row[1] for row in conn.execute("PRAGMA table_info(agent_tasks)")}
    if "mode" not in task_columns:
        conn.execute("ALTER TABLE agent_tasks ADD COLUMN mode TEXT NOT NULL DEFAULT 'general'")
    if "work_mode" not in task_columns:
        conn.execute("ALTER TABLE agent_tasks ADD COLUMN work_mode TEXT NOT NULL DEFAULT 'confirm'")
    if "provision_plan_id" not in task_columns:
        conn.execute("ALTER TABLE agent_tasks ADD COLUMN provision_plan_id INTEGER")
    if "provision_scope" not in task_columns:
        conn.execute("ALTER TABLE agent_tasks ADD COLUMN provision_scope TEXT NOT NULL DEFAULT ''")
    if "chat_id" not in task_columns:
        conn.execute("ALTER TABLE agent_tasks ADD COLUMN chat_id INTEGER")
        conn.execute("""INSERT INTO agent_chats(id,title,created_at)
                        SELECT id,substr(prompt,1,80),created_at FROM agent_tasks""")
        conn.execute("UPDATE agent_tasks SET chat_id=id")
    for column in ("model", "requested_model", "effort", "requested_effort", "activity_json"):
        if column not in task_columns:
            conn.execute(f"ALTER TABLE agent_tasks ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE INDEX IF NOT EXISTS agent_tasks_chat_id ON agent_tasks(chat_id,id)")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(servers)")}
    if "ssh_user" not in columns:
        conn.execute("ALTER TABLE servers ADD COLUMN ssh_user TEXT NOT NULL DEFAULT ''")
    if "ssh_password_enc" not in columns:
        conn.execute("ALTER TABLE servers ADD COLUMN ssh_password_enc TEXT NOT NULL DEFAULT ''")
    if "ssh_host_key" not in columns:
        conn.execute("ALTER TABLE servers ADD COLUMN ssh_host_key TEXT NOT NULL DEFAULT ''")
    if "ssh_auth_method" not in columns:
        conn.execute("ALTER TABLE servers ADD COLUMN ssh_auth_method TEXT NOT NULL DEFAULT 'password'")
    if "ssh_private_key_enc" not in columns:
        conn.execute("ALTER TABLE servers ADD COLUMN ssh_private_key_enc TEXT NOT NULL DEFAULT ''")
    if "ssh_key_passphrase_enc" not in columns:
        conn.execute("ALTER TABLE servers ADD COLUMN ssh_key_passphrase_enc TEXT NOT NULL DEFAULT ''")
    return conn


def init_app_settings():
    """Import legacy environment configuration once, then use encrypted DB settings."""
    defaults = {"REMNAWAVE_URL": "", "REMNAWAVE_TOKEN": "", "EGAMES_COOKIE": "", "CHEBURCHECK_TOKEN": "", "CLOUDFLARE_API_TOKEN": "", "VPN_INTERFACE": "dpvpn0"}
    crypt = cipher()
    with db() as conn:
        for key in PANEL_SETTING_KEYS:
            found = conn.execute("SELECT 1 FROM app_settings WHERE key=?", (key,)).fetchone()
            if not found:
                value = os.getenv(key, defaults[key])
                encrypted = crypt.encrypt(value.encode()).decode()
                conn.execute("INSERT INTO app_settings(key,value_enc) VALUES(?,?)", (key, encrypted))
        rows = conn.execute("SELECT key,value_enc FROM app_settings").fetchall()
    with APP_SETTINGS_LOCK:
        for row in rows:
            key = row["key"]
            if key not in PANEL_SETTING_KEYS:
                continue
            value = crypt.decrypt(row["value_enc"].encode()).decode()
            APP_SETTINGS[key] = value
            os.environ[key] = value


def update_app_settings(values):
    allowed = set(PANEL_SETTING_KEYS)
    if set(values) - allowed:
        raise ValueError("Неизвестная настройка")
    normalized = {}
    for key, value in values.items():
        value = str(value).strip()
        if len(value) > 4096:
            raise ValueError(f"Значение {key} слишком длинное")
        if key == "REMNAWAVE_URL" and value:
            parsed = urlsplit(value)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("Remnawave URL должен начинаться с http:// или https://")
            value = value.rstrip("/")
        if key == "VPN_INTERFACE" and value and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,32}", value):
            raise ValueError("Некорректное имя VPN-интерфейса")
        if key == "CLOUDFLARE_API_TOKEN" and value:
            value = normalize_cloudflare_token(value)
        normalized[key] = value
    crypt = cipher()
    with APP_SETTINGS_LOCK, db() as conn:
        for key, value in normalized.items():
            encrypted = crypt.encrypt(value.encode()).decode()
            conn.execute("INSERT INTO app_settings(key,value_enc,updated_at) VALUES(?,?,CURRENT_TIMESTAMP) ON CONFLICT(key) DO UPDATE SET value_enc=excluded.value_enc,updated_at=CURRENT_TIMESTAMP", (key, encrypted))
            APP_SETTINGS[key] = value
            os.environ[key] = value
    return normalized


def _connection_from_row(row, include_secret=False):
    item = dict(row)
    config = json.loads(cipher().decrypt(item.pop("config_enc").encode()).decode())
    item["models"] = json.loads(item.pop("models_json"))
    item["has_api_key"] = bool(config.get("api_key"))
    item["account"] = config.get("email", "")
    item["connected"] = bool((config.get("refresh_token") and not config.get("reauth_required")) or config.get("api_key"))
    if item["provider"] == "codex":
        item["model"] = config.get("selected_model") or ""
    if include_secret:
        item["config"] = config
    return item


def get_ai_connection(connection_id):
    with db() as conn:
        row = conn.execute("SELECT * FROM ai_connections WHERE id=?", (connection_id,)).fetchone()
    return _connection_from_row(row, include_secret=True) if row else None


def list_ai_connections():
    with db() as conn:
        rows = conn.execute("SELECT * FROM ai_connections ORDER BY id DESC").fetchall()
    return [_connection_from_row(row) for row in rows]


def _catalog_model(models, previous=""):
    if previous and any(item["id"] == previous for item in models):
        return previous
    default = next((item["id"] for item in models if item.get("is_default")), None)
    if default:
        return default
    usable = next((item["id"] for item in models if item["id"].startswith(("gpt-", "claude-", "o3", "o4"))), None)
    return usable or (models[0]["id"] if models else "")


def save_ai_connection(provider, label, base_url, model, config, connection_id=None):
    provider = str(provider or "").strip()
    label = str(label or "").strip()[:80]
    base_url = str(base_url or "").strip().rstrip("/")
    if provider not in {"openai", "anthropic", "openai-compatible"}:
        raise ValueError("Неизвестный тип API-провайдера")
    if not label or not base_url:
        raise ValueError("Укажи название и Base URL")
    old = get_ai_connection(connection_id) if connection_id else None
    if connection_id and (not old or old["provider"] == "codex"):
        raise ValueError("Подключение не найдено или управляется отдельно")
    api_key = str(config.get("api_key") or "").strip()
    if not api_key and old:
        api_key = old["config"].get("api_key", "")
    if not api_key or len(api_key) > 4096:
        raise ValueError("Укажи корректный API-ключ")
    models = fetch_api_models(provider, base_url, api_key)
    if not models:
        raise ValueError("Провайдер вернул пустой список моделей")
    encrypted = cipher().encrypt(json.dumps({"api_key": api_key}).encode()).decode()
    default = _catalog_model(models, str(model or (old or {}).get("model") or ""))
    catalog = json.dumps(models, ensure_ascii=False)
    with db() as conn:
        if old:
            conn.execute("""UPDATE ai_connections SET provider=?,label=?,base_url=?,model=?,config_enc=?,
                            models_json=?,models_loaded_at=CURRENT_TIMESTAMP,models_error='',updated_at=CURRENT_TIMESTAMP
                            WHERE id=?""", (provider,label,base_url,default,encrypted,catalog,connection_id))
            return int(connection_id)
        cur = conn.execute("""INSERT INTO ai_connections(provider,label,base_url,model,config_enc,models_json,models_loaded_at)
                             VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP)""", (provider,label,base_url,default,encrypted,catalog))
        return cur.lastrowid


def refresh_ai_catalog(connection_id):
    connection = get_ai_connection(connection_id)
    if not connection or not connection["connected"]:
        raise ValueError("Подключение не найдено")
    try:
        if connection["provider"] == "codex":
            import agent_runtime
            models = agent_runtime.list_codex_models()
        else:
            models = fetch_api_models(connection["provider"], connection["base_url"], connection["config"].get("api_key", ""))
        if not models:
            raise RuntimeError("Провайдер вернул пустой список моделей")
        with db() as conn:
            conn.execute("""UPDATE ai_connections SET models_json=?,models_loaded_at=CURRENT_TIMESTAMP,
                            models_error='',model=? WHERE id=? AND provider=? AND base_url=?""",
                         (json.dumps(models, ensure_ascii=False), _catalog_model(models, connection["model"]),
                          connection_id, connection["provider"], connection["base_url"]))
        return models
    except Exception as exc:
        with db() as conn:
            conn.execute("UPDATE ai_connections SET models_error=? WHERE id=?", (str(exc)[:300], connection_id))
        raise


def initialize_ai_catalogs(codex_only=False):
    for connection in list_ai_connections():
        if not connection["connected"] or (codex_only and connection["provider"] != "codex"):
            continue
        if connection["models"] and not codex_only:
            continue
        try:
            refresh_ai_catalog(connection["id"])
        except Exception:
            pass


def fetch_api_models(provider, base_url, api_key):
    if not api_key:
        raise ValueError("Укажи API-ключ")
    parsed = urlsplit(str(base_url).strip().rstrip("/"))
    if parsed.scheme not in {"http","https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Некорректный Base URL")
    path = parsed.path.rstrip("/") + "/models"
    headers = {"Accept": "application/json"}
    if provider == "anthropic":
        headers.update({"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        query={"limit":"1000"}
    else:
        headers["Authorization"] = f"Bearer {api_key}"
        query={}
    conn_type = RoutedHTTPSConnection if parsed.scheme == "https" else RoutedHTTPConnection
    kwargs = {"context": ssl.create_default_context()} if parsed.scheme == "https" else {}
    conn = conn_type(parsed.hostname, parsed.port, timeout=15, **kwargs)
    try:
        models=[]; after_id=""
        for _ in range(100):
            params=dict(query)
            if after_id: params["after_id"]=after_id
            target=path+(("?"+urllib.parse.urlencode(params)) if params else "")
            conn.request("GET", target or "/models", headers=headers)
            response=conn.getresponse(); raw=response.read(1_000_000)
            try: data=json.loads(raw) if raw else {}
            except json.JSONDecodeError: data={"message":raw[:500].decode("utf-8","replace")}
            if response.status>=300:
                error=data.get("error") if isinstance(data,dict) else None
                message=error.get("message") if isinstance(error,dict) else (data.get("message") if isinstance(data,dict) else "")
                safe_message=str(message or "проверь URL и ключ").replace(api_key, "[скрыто]")[:250]
                raise RuntimeError(f"HTTP {response.status}: {safe_message}")
            items=data.get("data",data.get("models",[])) if isinstance(data,dict) else []
            if isinstance(items,dict): items=items.get("data",[])
            for item in items if isinstance(items,list) else []:
                if isinstance(item,str): models.append({"id":item,"name":item})
                elif isinstance(item,dict):
                    model_id=item.get("id") or item.get("name")
                    if model_id:
                        model_id = str(model_id)
                        capabilities = item.get("capabilities") or {}
                        effort = capabilities.get("effort", {}) if isinstance(capabilities, dict) else {}
                        levels = item.get("supported_reasoning_efforts") or item.get("supportedReasoningEfforts") or []
                        if isinstance(effort, dict) and effort.get("supported"):
                            levels = [level for level in REASONING_EFFORTS
                                      if isinstance(effort.get(level), dict) and effort[level].get("supported")]
                        if not levels and provider == "openai" and model_id.startswith("gpt-6") and not model_id.endswith("-pro"):
                            levels = ["low", "medium", "high", "xhigh", "max"]
                        if not levels and provider == "openai" and re.match(r"^(gpt-5(?:[.\-]|$)|o[134](?:-|$))", model_id) and not any(
                            suffix in model_id for suffix in ("-chat", "-audio", "-image", "-transcribe", "-deep-research")
                        ):
                            levels = ["high"] if "-pro" in model_id else ["low", "medium", "high"]
                        models.append({"id":model_id,"name":str(item.get("display_name") or item.get("name") or model_id),
                                       "efforts": parse_reasoning_efforts(levels)})
            if provider!="anthropic" or not data.get("has_more") or not items: break
            after_id=data.get("last_id") or (items[-1].get("id","") if isinstance(items[-1],dict) else items[-1])
            if not after_id: raise RuntimeError("Провайдер не вернул курсор следующей страницы")
        else: raise RuntimeError("Слишком много страниц каталога моделей")
        return list({item["id"]: item for item in models}.values())
    finally:
        conn.close()


def test_ai_connection(connection):
    provider=connection["provider"]; config=connection["config"]
    if provider=="codex":
        return {"ok":bool(config.get("refresh_token")),"message":"Вход Codex подключён" if config.get("refresh_token") else "Codex не авторизован"}
    models=refresh_ai_catalog(connection["id"])
    return {"ok":True,"message":"Подключение успешно","models":[x["id"] for x in models[:100]]}


REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def parse_reasoning_efforts(items):
    if not isinstance(items, list):
        return []
    values = [item.get("reasoningEffort") if isinstance(item, dict) else item for item in items]
    levels = {value for value in values if isinstance(value, str)}
    return [level for level in REASONING_EFFORTS if level in levels]


def _b64url(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _http_json(url, method="GET", body=None, headers=None, timeout=20):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Ожидался HTTPS URL")
    conn = RoutedHTTPSConnection(parsed.hostname, parsed.port, timeout=timeout, context=ssl.create_default_context())
    try:
        conn.request(method, parsed.path or "/", body=body, headers=headers or {})
        response = conn.getresponse()
        raw = response.read(1_000_000)
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = {}
        if response.status >= 300:
            raise RuntimeError(f"HTTP {response.status}: {data.get('error_description') or data.get('error') or 'запрос отклонён'}")
        return data
    finally:
        conn.close()


def _codex_record():
    with db() as conn:
        row = conn.execute("SELECT * FROM ai_connections WHERE provider='codex' LIMIT 1").fetchone()
    if not row:
        return None
    result = dict(row)
    result["config"] = json.loads(cipher().decrypt(result.pop("config_enc").encode()).decode())
    return result


def _save_codex(config):
    encrypted = cipher().encrypt(json.dumps(config, ensure_ascii=False).encode()).decode()
    with db() as conn:
        row = conn.execute("SELECT id FROM ai_connections WHERE provider='codex' LIMIT 1").fetchone()
        if row:
            conn.execute("UPDATE ai_connections SET label=?,base_url=?,model=?,config_enc=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", ("Codex · ChatGPT", "https://api.openai.com/v1", "codex", encrypted, row["id"]))
        else:
            conn.execute("INSERT INTO ai_connections(provider,label,base_url,model,config_enc) VALUES('codex','Codex · ChatGPT','https://api.openai.com/v1','codex',?)", (encrypted,))


def _codex_identity(id_token, nonce, client_id):
    parts = id_token.split(".")
    if len(parts) != 3:
        raise ValueError("Некорректный ID token")
    header = json.loads(base64.urlsafe_b64decode(parts[0] + "=" * (-len(parts[0]) % 4)))
    claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    if header.get("alg") != "RS256":
        raise ValueError("Неподдерживаемая подпись ID token")
    jwks = _http_json("https://auth.openai.com/.well-known/jwks.json")
    key_data = next((key for key in jwks.get("keys", []) if key.get("kid") == header.get("kid")), None)
    if not key_data:
        raise ValueError("Ключ подписи OpenAI не найден")
    pub = rsa.RSAPublicNumbers(int.from_bytes(base64.urlsafe_b64decode(key_data["e"] + "=" * (-len(key_data["e"]) % 4)), "big"), int.from_bytes(base64.urlsafe_b64decode(key_data["n"] + "=" * (-len(key_data["n"]) % 4)), "big")).public_key()
    pub.verify(base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4)), f"{parts[0]}.{parts[1]}".encode(), padding.PKCS1v15(), hashes.SHA256())
    audience = claims.get("aud")
    audience_ok = client_id in audience if isinstance(audience, list) else audience == client_id
    if claims.get("iss") != "https://auth.openai.com":
        raise ValueError("ID token: issuer не совпал")
    if not audience_ok:
        raise ValueError("ID token: audience не совпал с выданным client_id")
    if int(claims.get("exp", 0)) + 60 <= time.time():
        raise ValueError("ID token уже истёк (проверь часы системы)")
    if claims.get("nonce") != nonce:
        raise ValueError("ID token: nonce не совпал с этой попыткой входа")
    if not claims.get("sub"):
        raise ValueError("ID token не содержит subject")
    return claims


class CodexCallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        global CODEX_OAUTH_PENDING, CODEX_OAUTH_RESULT
        parsed = urlsplit(self.path)
        if parsed.path != "/auth/callback":
            self.send_error(404)
            return
        query = urllib.parse.parse_qs(parsed.query)
        with CODEX_OAUTH_LOCK:
            pending = CODEX_OAUTH_PENDING
            if not pending or query.get("state", [""])[0] != pending["state"]:
                CODEX_OAUTH_RESULT = {"status": "error", "message": "OAuth state не совпал; начни вход заново"}
                page = "Вход не подтверждён. Можно закрыть эту вкладку."
            elif query.get("error"):
                CODEX_OAUTH_RESULT = {"status": "error", "message": "Вход Codex отменён или отклонён"}
                CODEX_OAUTH_PENDING = None
                page = "Вход отменён. Можно закрыть эту вкладку."
            else:
                code = query.get("code", [""])[0]
                client_id = query.get("client_id", [pending["client_id"]])[0]
                if not code or (pending["client_id"] != "dynamic_agent_client" and client_id != pending["client_id"]) or (pending["client_id"] == "dynamic_agent_client" and client_id == "dynamic_agent_client"):
                    CODEX_OAUTH_RESULT = {"status": "error", "message": "OAuth callback неполный или client_id не совпал"}
                    CODEX_OAUTH_PENDING = None
                    page = "Вход не завершён. Можно закрыть эту вкладку."
                else:
                    pending = dict(pending)
                    pending["code"] = code
                    pending["client_id"] = client_id
                    CODEX_OAUTH_PENDING = pending
                    CODEX_OAUTH_RESULT = {"status": "processing", "message": "Завершаю авторизацию…"}
                    page = "Авторизация получена. Можно закрыть эту вкладку и вернуться в Remna Control."
        body = f"<!doctype html><meta charset='utf-8'><title>Remna Control</title><p>{page}</p>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if CODEX_OAUTH_RESULT.get("status") == "processing":
            threading.Thread(target=complete_codex_oauth, daemon=True).start()

    def log_message(self, fmt, *args):
        pass


def complete_codex_oauth():
    global CODEX_OAUTH_PENDING, CODEX_OAUTH_RESULT
    try:
        with CODEX_OAUTH_LOCK:
            pending = dict(CODEX_OAUTH_PENDING or {})
        form = urllib.parse.urlencode({"grant_type": "authorization_code", "client_id": pending["client_id"], "code": pending["code"], "code_verifier": pending["verifier"], "redirect_uri": CODEX_REDIRECT_URI, "resource": "https://api.openai.com/v1"}).encode()
        tokens = _http_json("https://auth.openai.com/api/accounts/oauth/token", "POST", form, {"Content-Type": "application/x-www-form-urlencoded"})
        scopes = str(tokens.get("scope", "")).split()
        if "chatgpt.tokens.use.direct" not in scopes or not tokens.get("refresh_token"):
            raise ValueError("Аккаунт не выдал право ChatGPT plan usage или refresh token")
        claims = _codex_identity(tokens.get("id_token", ""), pending["nonce"], pending["client_id"])
        config = {**tokens, "client_id": pending["client_id"], "ext_agent_host_id": pending["host_id"], "subject": claims["sub"], "email": claims.get("email", ""), "scopes": scopes, "expires_at": int(time.time()) + int(tokens.get("expires_in", 3600))}
        _save_codex(config)
        result = {"status": "connected", "email": config["email"]}
        threading.Thread(target=initialize_ai_catalogs, kwargs={"codex_only": True}, daemon=True).start()
    except Exception as exc:
        result = {"status": "error", "message": f"Авторизация Codex не завершилась: {type(exc).__name__}: {str(exc)[:180]}"}
    with CODEX_OAUTH_LOCK:
        CODEX_OAUTH_PENDING = None
        CODEX_OAUTH_RESULT = result


def start_codex_callback():
    global CODEX_CALLBACK_SERVER
    if CODEX_CALLBACK_SERVER:
        return
    server = ThreadingHTTPServer(("127.0.0.1", 1455), CodexCallbackHandler)
    server.daemon_threads = True
    CODEX_CALLBACK_SERVER = server
    threading.Thread(target=server.serve_forever, name="codex-oauth-callback", daemon=True).start()


def get_server(server_id):
    with db() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id=?", (server_id,)).fetchone()
    return dict(row) if row else None


def fetch_host_key(server):
    sock = routed_socket(server["address"], server["ssh_port"], timeout=7)
    try:
        transport = paramiko.Transport(sock)
        transport.start_client(timeout=7)
        key = transport.get_remote_server_key()
        transport.close()
        key_b64 = base64.b64encode(key.asbytes()).decode()
        fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
        return key.get_name(), key_b64, fingerprint
    finally:
        sock.close()


def ssh_check(server, *, on_command=None):
    key_type, key_b64, fingerprint = fetch_host_key(server)
    if not server["ssh_host_key"]:
        return {"ok": False, "needs_trust": True, "fingerprint": fingerprint, "message": "Первое подключение: сверь и подтверди отпечаток SSH host key."}
    if server["ssh_host_key"] != f"{key_type} {key_b64}":
        return {"ok": False, "key_changed": True, "fingerprint": fingerprint, "message": "SSH host key изменился. Вход заблокирован до повторной проверки отпечатка."}
    pkey = paramiko.PKey.from_type_string(key_type, base64.b64decode(key_b64))
    host = server["address"] if server["ssh_port"] == 22 else f"[{server['address']}]:{server['ssh_port']}"
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.get_host_keys().add(host, key_type, pkey)
    try:
        client.connect(server["address"], port=server["ssh_port"], username=server["ssh_user"], sock=routed_socket(server["address"], server["ssh_port"], 7),
                       timeout=7, banner_timeout=7, auth_timeout=7, allow_agent=False, look_for_keys=False,
                       **auth_options(server))
        command = "hostname; uname -srm; (uptime -p 2>/dev/null || uptime); awk '/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2} END{if(t) printf \"%.0f%%\\n\",(t-a)*100/t; else print \"—\"}' /proc/meminfo; df -P / | awk 'NR==2{print $5}'; awk '{print $1, $2, $3}' /proc/loadavg; nproc"
        if on_command:
            on_command(command)
        _, stdout, _ = client.exec_command(command, timeout=7)
        info = stdout.read(4096).decode("utf-8", "replace").strip().splitlines()
        fields = info + [""] * max(0, 7-len(info))
        return {"ok": True, "fingerprint": fingerprint, "hostname": fields[0] or server["address"],
                "system": fields[1] or "SSH доступен", "uptime": fields[2], "memory_used": fields[3],
                "disk_used": fields[4], "load": fields[5], "cpu_count": fields[6],
                "message": f"SSH подключение успешно · {server['ssh_user']}"}
    finally:
        client.close()


def auth_options(server):
    crypt = cipher()
    if server["ssh_auth_method"] == "key":
        private_key = crypt.decrypt(server["ssh_private_key_enc"].encode()).decode()
        encrypted_passphrase = server["ssh_key_passphrase_enc"]
        passphrase = crypt.decrypt(encrypted_passphrase.encode()).decode() if encrypted_passphrase else None
        key_classes = (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey)
        if private_key.lstrip().startswith(("ssh-ed25519 ", "ssh-rsa ", "ecdsa-sha2-")):
            raise ValueError("Похоже, вставлен публичный ключ (.pub). Нужен приватный ключ из файла без суффикса .pub.")

        def parse_key(text):
            errors = []
            for key_class in key_classes:
                try:
                    return key_class.from_private_key(io.StringIO(text), password=passphrase), errors
                except (paramiko.SSHException, ValueError, TypeError) as exc:
                    errors.append(str(exc))
            return None, errors

        key, errors = parse_key(private_key)
        if key:
            return {"pkey": key}
        # Also accept PKCS#8 PEM and convert it in memory to OpenSSH format.
        try:
            loaded = serialization.load_pem_private_key(private_key.encode(), password=passphrase.encode() if passphrase else None)
            converted = loaded.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()).decode()
            key, converted_errors = parse_key(converted)
            if key:
                return {"pkey": key}
            errors += converted_errors
        except (ValueError, TypeError, serialization.UnsupportedAlgorithm) as exc:
            errors.append(str(exc))
        raise ValueError("Приватный ключ не распознан. Нужен закрытый OpenSSH/PKCS#8 ключ ED25519, RSA или ECDSA; для зашифрованного ключа проверь парольную фразу.")
    password = crypt.decrypt(server["ssh_password_enc"].encode()).decode()
    return {"password": password}


def open_pinned_ssh(server):
    key_type, key_b64, fingerprint = fetch_host_key(server)
    if not server["ssh_host_key"]:
        raise ValueError(f"HOST_KEY_UNTRUSTED:{fingerprint}")
    if server["ssh_host_key"] != f"{key_type} {key_b64}":
        raise ValueError(f"HOST_KEY_CHANGED:{fingerprint}")
    host_key = paramiko.PKey.from_type_string(key_type, base64.b64decode(key_b64))
    host = server["address"] if server["ssh_port"] == 22 else f"[{server['address']}]:{server['ssh_port']}"
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.get_host_keys().add(host, key_type, host_key)
    try:
        client.connect(server["address"], port=server["ssh_port"], username=server["ssh_user"],
                       sock=routed_socket(server["address"], server["ssh_port"], 10),
                       timeout=10, banner_timeout=10, auth_timeout=10,
                       allow_agent=False, look_for_keys=False, **auth_options(server))
        return client, fingerprint
    except Exception:
        client.close()
        raise


def open_interactive_ssh(server, columns=100, rows=28):
    client, _ = open_pinned_ssh(server)
    try:
        channel = client.get_transport().open_session()
        channel.get_pty(term="xterm-256color", width=columns, height=rows)
        channel.invoke_shell()
        channel.settimeout(0.1)
        return client, channel
    except Exception:
        client.close()
        raise


async def terminal_websocket(websocket):
    origin = websocket.request.headers.get("Origin", "")
    if origin not in panel_http_origins():
        await websocket.close(code=1008, reason="Origin rejected")
        return
    requested = urlsplit(websocket.request.path)
    if requested.path != "/ssh":
        await websocket.close(code=1008, reason="Invalid terminal path")
        return
    digest = panel_auth.session_digest(websocket.request.headers, origin)
    if not await asyncio.to_thread(panel_auth.authorized, DB, digest, origin):
        await websocket.close(code=1008, reason="Panel login required")
        return
    query = requested.query
    params = dict(part.split("=", 1) if "=" in part else (part, "") for part in query.split("&") if part)
    token = params.get("token", "")
    with TERMINAL_TOKENS_LOCK:
        candidate = TERMINAL_TOKENS.get(token)
        entry = TERMINAL_TOKENS.pop(token) if candidate and candidate.get("session") == digest else None
    if not entry or entry["expires"] < time.time() or entry.get("origin") != origin:
        await websocket.close(code=1008, reason="Terminal token expired")
        return
    server = get_server(entry["server_id"])
    if not server:
        await websocket.close(code=1008, reason="Server not found")
        return
    client = None
    channel = None
    try:
        client, channel = await asyncio.to_thread(open_interactive_ssh, server, entry["columns"], entry["rows"])
        await websocket.send(json.dumps({"type": "status", "message": f"SSH подключён: {server['name']} · {server['ssh_user']}"}, ensure_ascii=False))

        async def receive_input():
            async for message in websocket:
                try:
                    payload = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if payload.get("type") == "input":
                    channel.send(str(payload.get("data", "")).encode("utf-8"))
                elif payload.get("type") == "resize":
                    cols = max(20, min(int(payload.get("cols", entry["columns"])), 400))
                    rows = max(5, min(int(payload.get("rows", entry["rows"])), 200))
                    channel.resize_pty(width=cols, height=rows)

        async def send_output():
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            while not channel.closed:
                try:
                    if channel.recv_ready():
                        data = channel.recv(32768)
                        if data:
                            text = decoder.decode(data)
                            if text:
                                await websocket.send(json.dumps({"type": "output", "data": text}))
                    elif channel.exit_status_ready():
                        break
                    else:
                        await asyncio.sleep(0.015)
                except socket.timeout:
                    await asyncio.sleep(0.015)

        async def watch_session():
            while await asyncio.to_thread(panel_auth.authorized, DB, digest, origin):
                await asyncio.sleep(2)
            await websocket.close(code=1008, reason="Panel session ended")

        done, pending = await asyncio.wait(tuple(asyncio.create_task(fn()) for fn in
                                              (receive_input, send_output, watch_session)),
                                           return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            if task.exception():
                raise task.exception()
    except Exception as exc:
        try:
            await websocket.send(json.dumps({"type": "error", "message": f"SSH: {type(exc).__name__}: {str(exc)[:180]}"}, ensure_ascii=False))
        except Exception:
            pass
    finally:
        if channel:
            channel.close()
        if client:
            client.close()


def start_websocket_server():
    async def run_server():
        await websocket_serve(terminal_websocket, "127.0.0.1", WEBSOCKET_PORT,
                              origins=panel_http_origins(),
                              max_size=65536, ping_interval=20, ping_timeout=20, close_timeout=2)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(run_server())
    loop.run_forever()


def start_vpn_proxy():
    from vpn_proxy import start
    start()


def run_remote_command(server, command, timeout):
    key_type, key_b64, fingerprint = fetch_host_key(server)
    if not server["ssh_host_key"]:
        raise ValueError(f"HOST_KEY_UNTRUSTED:{fingerprint}")
    if server["ssh_host_key"] != f"{key_type} {key_b64}":
        raise ValueError(f"HOST_KEY_CHANGED:{fingerprint}")
    pkey = paramiko.PKey.from_type_string(key_type, base64.b64decode(key_b64))
    host = server["address"] if server["ssh_port"] == 22 else f"[{server['address']}]:{server['ssh_port']}"
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.get_host_keys().add(host, key_type, pkey)
    try:
        client.connect(server["address"], port=server["ssh_port"], username=server["ssh_user"], sock=routed_socket(server["address"], server["ssh_port"], 7),
                       timeout=7, banner_timeout=7, auth_timeout=7, allow_agent=False, look_for_keys=False,
                       **auth_options(server))
        _, stdout, stderr = client.exec_command(command, timeout=timeout, get_pty=False)
        channel = stdout.channel
        channel.settimeout(timeout)
        out = stdout.read(32769).decode("utf-8", "replace")[:32768]
        err = stderr.read(32769).decode("utf-8", "replace")[:32768]
        code = channel.recv_exit_status()
        return {"exit_code": code, "stdout": out, "stderr": err, "fingerprint": fingerprint}
    finally:
        client.close()


def local_http_hosts():
    port = int(os.getenv("PORT", "8765"))
    hosts = [f"{host}:{port}" for host in LOCAL_HTTP_HOSTS]
    return hosts + list(LOCAL_HTTP_HOSTS) if port == 80 else hosts


def local_http_origins():
    return [f"http://{host}" for host in local_http_hosts()]


def public_panel_origin():
    value = os.getenv("PANEL_PUBLIC_ORIGIN", "").strip()
    if not value:
        return ""
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
            or not parsed.hostname or not parsed.port):
        raise ValueError("PANEL_PUBLIC_ORIGIN: укажи https://IP:порт без пути")
    address = ipaddress.ip_address(parsed.hostname)
    host = f"[{address}]" if address.version == 6 else str(address)
    if value != f"https://{host}:{parsed.port}":
        raise ValueError(f"PANEL_PUBLIC_ORIGIN: используй https://{host}:{parsed.port}")
    return value


def panel_http_origins():
    public = public_panel_origin()
    return local_http_origins() + ([public] if public else [])


class Handler(BaseHTTPRequestHandler):
    def parse_request(self):
        if not super().parse_request():
            return False
        path = urlsplit(self.path).path
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or not ipaddress.ip_address(self.client_address[0]).is_loopback:
            self.send_json(403, {"error": "Недопустимый адрес доступа"})
            return False
        host = hosts[0].lower()
        public = public_panel_origin()
        self.is_public = bool(public and f"https://{host}" == public
                              and self.headers.get_all("X-Forwarded-Proto") == ["https"])
        if not self.is_public and host not in local_http_hosts():
            self.send_json(403, {"error": "Недопустимый адрес доступа"})
            return False
        self.browser_origin = public if self.is_public else f"http://{host}"
        origin = self.headers.get("Origin")
        if origin is not None and origin != self.browser_origin:
            self.send_json(403, {"error": "Источник запроса не совпадает с адресом панели"})
            return False
        if path == "/mcp":
            if self.is_public:
                self.send_json(404, {"error": "Маршрут недоступен"})
                return False
            return True
        if self.command == "POST" and path in {"/login", "/auth/setup"}:
            if origin != self.browser_origin or path == "/auth/setup" and self.is_public:
                self.send_json(403, {"error": "Недопустимый источник запроса входа"})
                return False
            return True
        if self.command == "GET" and (path in PUBLIC_ASSETS or path == "/login" or (path == "/api/health" and not self.is_public)):
            return True
        self.panel_session = panel_auth.session_digest(self.headers, self.browser_origin)
        if not panel_auth.authorized(DB, self.panel_session, self.browser_origin):
            if self.command == "GET" and path in {"/", "/index.html"}:
                self.redirect("/login")
            else:
                self.send_json(401, {"error": "Войди в панель"}, {"X-Remna-Auth-Required": "1"})
            return False
        if self.command in {"POST", "PUT", "PATCH", "DELETE"} and origin != self.browser_origin:
            self.send_json(403, {"error": "Источник запроса не подтверждён"})
            return False
        return True

    def redirect(self, location, cookie=None):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def send_json(self, status, value, headers=None):
        raw = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def login_page(self, message="", status=200):
        setup = not panel_auth.configured(DB)
        heading = "Установка пароля" if setup else "Вход в панель"
        description = "Создай пароль администратора панели." if setup else "Введи пароль Remna Control."
        form = ""
        if setup and self.is_public:
            description = "Пароль ещё не задан. Настрой его через локальный доступ или на сервере."
        elif setup:
            form = ("""<form method="post" action="/auth/setup">
                <label>Новый пароль<input type="password" name="password" required minlength="12" maxlength="256" autocomplete="new-password"></label>
                <label>Повтори пароль<input type="password" name="confirmation" required minlength="12" maxlength="256" autocomplete="new-password"></label>
                <button class="primary" type="submit">Установить пароль</button>
                </form>""")
        else:
            form = ("""<form method="post" action="/login">
                <label>Пароль<input type="password" name="password" required maxlength="256" autocomplete="current-password"></label>
                <button class="primary" type="submit">Войти</button>
                </form>""")
        alert = f'<p class="auth-error" role="alert">{html.escape(message)}</p>' if message else ""
        raw = (ROOT / "auth.html").read_text(encoding="utf-8").format(
            heading=heading, description=description, message=alert, form=form).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                         "frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        if status == 429:
            self.send_header("Retry-After", str(panel_auth.ATTEMPT_WINDOW))
        self.end_headers()
        self.wfile.write(raw)

    def submit_login(self, path):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192 or self.headers.get_content_type() != "application/x-www-form-urlencoded":
                raise ValueError()
            fields = urllib.parse.parse_qs(self.rfile.read(length).decode(), max_num_fields=4)
        except (UnicodeError, ValueError):
            return self.login_page("Некорректные данные формы", 400)
        password = fields.get("password", [""])[0]
        if path == "/auth/setup":
            if password != fields.get("confirmation", [""])[0]:
                return self.login_page("Пароли не совпадают", 400)
            try:
                panel_auth.set_password(DB, password, initial=True)
            except ValueError as exc:
                return self.login_page(str(exc), 400)
        client = self.client_address[0]
        if self.is_public:
            # Caddy overwrites the forwarded address on its local backend connection.
            forwarded = self.headers.get("X-Forwarded-For", "").rsplit(",", 1)[-1].strip()
            try:
                client = str(ipaddress.ip_address(forwarded))
            except ValueError:
                pass
        result, generation = panel_auth.verify_password(DB, password, client)
        if result == "limited":
            return self.login_page("Слишком много попыток. Повтори через минуту.", 429)
        if result == "valid":
            token = panel_auth.new_session(DB, self.browser_origin, generation)
            if token:
                panel_auth.revoke(DB, panel_auth.session_digest(self.headers, self.browser_origin))
                return self.redirect("/", panel_auth.cookie(self.browser_origin, token))
        return self.login_page("Неверный пароль", 401)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/login":
            digest = panel_auth.session_digest(self.headers, self.browser_origin)
            return self.redirect("/") if panel_auth.authorized(DB, digest, self.browser_origin) else self.login_page()
        if path == "/mcp":
            self.send_response(405); self.send_header("Allow", "POST"); self.send_header("Content-Length", "0"); self.end_headers(); return
        if path == "/api/automation/tasks":
            import agent_runtime
            return self.send_json(200,agent_runtime.list_tasks())
        if path == "/api/automation/approvals":
            import mcp_runtime
            return self.send_json(200,mcp_runtime.approval_rows())
        if path == "/api/automation/provisioning/guide":
            import provisioning
            return self.send_json(200, {"text": provisioning.guide()})
        if path == "/api/automation/provisioning":
            import provisioning
            return self.send_json(200, provisioning.list_plans())
        if path == "/api/mcp/status":
            import mcp_runtime
            return self.send_json(200,{"endpoint":"http://127.0.0.1:8765/mcp","configured":bool(mcp_runtime._mcp_token(False))})
        if len(path.strip("/").split("/")) == 4 and path.startswith("/api/automation/tasks/"):
            import agent_runtime
            try: task=agent_runtime.get_task(int(path.strip("/").split("/")[3]))
            except ValueError: task=None
            return self.send_json(200 if task else 404,task or {"error":"Задача не найдена"})
        if path == "/api/ai/connections":
            items = list_ai_connections()
            return self.send_json(200, [{k:v for k,v in item.items() if k != "config_enc"} for item in items])
        if path == "/api/ai/codex/status":
            record = _codex_record()
            with CODEX_OAUTH_LOCK:
                result = dict(CODEX_OAUTH_RESULT)
            config = record["config"] if record else {}
            return self.send_json(200, {"connected": bool(config.get("refresh_token") and not config.get("reauth_required")),
                "reauth_required": bool(config.get("reauth_required")), "account": config.get("email", ""),
                "selected_model":config.get("selected_model",""), "auth": result})
        if path == "/api/ai/codex/models":
            try:
                record = _codex_record()
                if not record:
                    return self.send_json(404, {"error": "Codex не подключён"})
                return self.send_json(200, {"models": refresh_ai_catalog(record["id"])})
            except Exception as exc:
                return self.send_json(502,{"error":f"Не удалось загрузить модели Codex: {type(exc).__name__}: {str(exc)[:240]}"})
        if path == "/api/agent/chats":
            import agent_runtime
            return self.send_json(200, agent_runtime.list_chats())
        chat_path = re.fullmatch(r"/api/agent/chats/(\d{1,12})", path)
        if chat_path:
            import agent_runtime
            chat = agent_runtime.read_chat(int(chat_path[1]))
            return self.send_json(200, chat) if chat else self.send_json(404, {"error": "Чат не найден"})
        if path == "/api/servers":
            with db() as conn:
                rows = conn.execute("SELECT * FROM servers ORDER BY id DESC").fetchall()
            safe_rows = []
            for row in rows:
                item = dict(row)
                item.pop("ssh_password_enc", None)
                item.pop("ssh_private_key_enc", None)
                item.pop("ssh_key_passphrase_enc", None)
                safe_rows.append(item)
            return self.send_json(200, safe_rows)
        if path == "/api/jobs":
            with db() as conn:
                rows = conn.execute("SELECT id,server_id,command,exit_code,created_at FROM jobs ORDER BY id DESC LIMIT 100").fetchall()
            return self.send_json(200, [dict(row) for row in rows])
        bits = path.strip("/").split("/")
        if len(bits) == 5 and bits[:2] == ["api", "servers"] and bits[2].isdigit() and bits[3:] == ["ssh", "check"]:
            server = get_server(int(bits[2]))
            if not server:
                return self.send_json(404, {"error": "Сервер не найден"})
            try:
                return self.send_json(200, ssh_check(server))
            except paramiko.AuthenticationException:
                return self.send_json(200, {"ok": False, "message": "SSH доступен, но логин или пароль не подошёл"})
            except (socket.timeout, TimeoutError):
                return self.send_json(200, {"ok": False, "message": "Истекло время ожидания SSH"})
            except Exception as exc:
                return self.send_json(200, {"ok": False, "message": f"SSH ошибка: {type(exc).__name__}: {str(exc)[:180]}"})
        if path == "/api/remnawave/status":
            configured = bool(os.getenv("REMNAWAVE_URL") and os.getenv("REMNAWAVE_TOKEN"))
            if not os.getenv("REMNAWAVE_URL"):
                return self.send_json(200, {"configured": False, "ok": False, "message": "Укажи REMNAWAVE_URL в .env"})
            if not os.getenv("REMNAWAVE_TOKEN"):
                return self.send_json(200, {"configured": True, "ok": False, "message": "Укажи API-токен Remnawave в REMNAWAVE_TOKEN"})
            try:
                status, _ = remnawave_request("GET", "/nodes")
                msg = f"API Remnawave доступен (HTTP {status})" if status < 300 else f"API вернул HTTP {status}"
                if status in (401, 403):
                    msg += "; проверь API-токен и eGames cookie"
                return self.send_json(200, {"configured": configured, "ok": status < 300, "message": msg})
            except Exception as exc:
                return self.send_json(200, {"configured": configured, "ok": False, "message": f"Нет соединения через системный маршрут/TUN: {type(exc).__name__}"})
        api_path = remnawave_api_path(path)
        if api_path and self.command in {"GET"}:
            try:
                status, data = remnawave_request("GET", api_path)
                return self.send_json(status, data)
            except Exception as exc:
                return self.send_json(502, {"error": f"Remnawave: {type(exc).__name__}: {str(exc)[:240]}"})
        if path == "/api/health":
            return self.send_json(200, {"ok": True})
        if path == "/api/cloudflare/zones":
            try:
                return self.send_json(200, {"zones": cloudflare_list_zones()})
            except ValueError as exc:
                return self.send_json(400, {"error": str(exc)})
            except OSError:
                return self.send_json(502, {"error": "Нет связи с API Cloudflare. Проверь сетевой маршрут панели."})
            except Exception as exc:
                return self.send_json(502, {"error": str(exc)[:400]})
        if path.startswith("/api/cloudflare/zones/") and path.endswith("/dns-records"):
            zone_id = path.split("/")[4]
            try:
                return self.send_json(200, {"records": cloudflare_list_dns_records(zone_id)})
            except Exception as exc:
                return self.send_json(502, {"error": f"Cloudflare: {type(exc).__name__}: {str(exc)[:240]}"})
        if path == "/api/settings":
            import cdn
            return self.send_json(200, {
                "remnawave_url": APP_SETTINGS.get("REMNAWAVE_URL", ""),
                "vpn_interface": APP_SETTINGS.get("VPN_INTERFACE", "dpvpn0"),
                "has_remnawave_token": bool(APP_SETTINGS.get("REMNAWAVE_TOKEN")),
                "has_egames_cookie": bool(APP_SETTINGS.get("EGAMES_COOKIE")),
                "has_cheburcheck_token": bool(APP_SETTINGS.get("CHEBURCHECK_TOKEN")),
                "has_cloudflare_api_token": bool(APP_SETTINGS.get("CLOUDFLARE_API_TOKEN")),
                "cdn_connections": {provider: cdn.connection_info(provider) for provider in cdn.PROVIDERS},
                "remnawave_configured": bool(APP_SETTINGS.get("REMNAWAVE_URL") and APP_SETTINGS.get("REMNAWAVE_TOKEN")),
            })
        if path == "/api/runtime":
            interface = active_vpn_interface()
            return self.send_json(200, {"vpn_active": bool(interface), "vpn_interface": interface})
        asset = STATIC_ASSETS.get(path)
        if not asset:
            self.send_error(404)
            return
        filename, content_type = asset
        file_path = ROOT / filename
        if not file_path.is_file() or ROOT not in file_path.resolve().parents:
            self.send_error(404)
            return
        raw = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        if filename == "index.html":
            ws_sources = self.browser_origin.replace("https://", "wss://", 1) if self.is_public else (
                " ".join(f"ws://{host}:{WEBSOCKET_PORT}" for host in LOCAL_HTTP_HOSTS))
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
                             f"object-src 'none'; base-uri 'none'; form-action 'self'; connect-src 'self' {ws_sources}")
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        path = urlparse(self.path).path
        if path in {"/login", "/auth/setup"}:
            return self.submit_login(path)
        if path == "/logout":
            panel_auth.revoke(DB, self.panel_session)
            return self.redirect("/login", panel_auth.cookie(self.browser_origin))
        try:
            raw_body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            body = json.loads(raw_body) if raw_body else {}
            parts = path.strip("/").split("/")
            if path == "/mcp":
                import mcp_runtime
                return mcp_runtime.handle_http(self,body)
            if path == "/api/automation/tasks":
                import agent_runtime
                task_id=agent_runtime.start_task(body.get("prompt",""),body.get("provider","codex"),body.get("mode","general"),model=body.get("model"))
                return self.send_json(202,{"id":task_id,"status":"queued"})
            chat_message = re.fullmatch(r"/api/agent/chats/(\d{1,12})/messages", path)
            if chat_message or path == "/api/agent/chats":
                import agent_runtime
                task_id = agent_runtime.start_task(
                    body.get("prompt", ""), "codex", model=body.get("model"), effort=body.get("effort"),
                    chat_id=int(chat_message[1]) if chat_message else None, work_mode=body.get("work_mode", "confirm"),
                )
                task = agent_runtime.get_task(task_id)
                return self.send_json(202, {"task_id": task_id, "chat_id": task["chat_id"]})
            change_model = re.fullmatch(r"/api/agent/tasks/(\d{1,12})/model", path)
            if change_model:
                import agent_runtime
                return self.send_json(200, agent_runtime.request_model(int(change_model[1]), body.get("model"), body.get("effort")))
            stop_task = re.fullmatch(r"/api/agent/tasks/(\d{1,12})/stop", path)
            if stop_task:
                import agent_runtime
                status = agent_runtime.request_stop(int(stop_task[1]))
                return self.send_json(200, {"status": status}) if status else self.send_json(404, {"error": "Ответ не найден"})
            refresh_models = re.fullmatch(r"/api/ai/connections/(\d{1,12})/models", path)
            if refresh_models:
                try:
                    return self.send_json(200, {"models": refresh_ai_catalog(int(refresh_models[1]))})
                except (ValueError, RuntimeError, OSError) as exc:
                    return self.send_json(502, {"error": str(exc)[:300]})
            if path == "/api/automation/provisioning":
                import provisioning
                try:
                    return self.send_json(200, provisioning.prepare(body))
                except ValueError as exc:
                    return self.send_json(400, {"error": str(exc)})
                except Exception as exc:
                    return self.send_json(502, {"error": str(exc)[:240]})
            provision_start = re.fullmatch(r"/api/automation/provisioning/(\d{1,12})/start", path)
            if provision_start:
                import provisioning
                try:
                    task_id = provisioning.start_plan(int(provision_start[1]), body.get("provider", "codex"))
                    return self.send_json(202, {"id": task_id, "status": "queued"})
                except LookupError as exc:
                    return self.send_json(404, {"error": str(exc)})
                except ValueError as exc:
                    return self.send_json(400, {"error": str(exc)})
                except Exception as exc:
                    return self.send_json(502, {"error": str(exc)[:240]})
            if path == "/api/mcp/token/rotate":
                import mcp_runtime
                return self.send_json(200,{"token":mcp_runtime.rotate_mcp_token()})
            cdn_connection = re.fullmatch(r"/api/cdn/(yandex|vk)/(connect|disconnect)", path)
            if cdn_connection:
                import cdn
                provider, action = cdn_connection.groups()
                try:
                    if action == "connect":
                        return self.send_json(200, cdn.configure(provider, body))
                    cdn.disconnect(provider)
                    return self.send_json(200, {"configured": False})
                except ValueError as exc:
                    return self.send_json(400, {"error": str(exc)})
                except (RuntimeError, OSError) as exc:
                    return self.send_json(502, {"error": str(exc)[:240]})
            if path == "/api/cloudflare/connect":
                try:
                    token = normalize_cloudflare_token(body.get("token") if isinstance(body, dict) else None)
                    zones = cloudflare_list_zones(token=token)
                    if not zones:
                        return self.send_json(422, {"error": "Cloudflare не вернул зоны. Проверь Zone → Zone → Read и Zone Resources токена."})
                    update_app_settings({"CLOUDFLARE_API_TOKEN": token})
                    return self.send_json(200, {"saved": True, "zones": zones})
                except ValueError as exc:
                    return self.send_json(400, {"error": str(exc)})
                except OSError:
                    return self.send_json(502, {"error": "Нет связи с API Cloudflare. Проверь сетевой маршрут панели."})
                except RuntimeError as exc:
                    return self.send_json(502, {"error": str(exc)[:400]})
            if path == "/api/ai/models":
                try:
                    connection_id=body.get("connection_id")
                    provider=str(body.get("provider","")); base_url=str(body.get("base_url","")); api_key=str(body.get("api_key",""))
                    if connection_id:
                        existing=get_ai_connection(int(connection_id))
                        if not existing or existing["provider"]!=provider: return self.send_json(404,{"error":"Подключение не найдено"})
                        if not api_key: api_key=existing["config"].get("api_key","")
                    if provider not in {"openai","anthropic","openai-compatible"}: return self.send_json(400,{"error":"Неизвестный тип провайдера"})
                    return self.send_json(200,{"models":fetch_api_models(provider,base_url,api_key)})
                except ValueError as exc:
                    return self.send_json(400,{"error":str(exc)})
                except Exception as exc:
                    return self.send_json(502,{"error":f"Не удалось загрузить список моделей: {type(exc).__name__}: {str(exc)[:240]}"})
            if len(parts)==4 and parts[:3]==["api","automation","approvals"] and parts[3].isdigit():
                approval_id=int(parts[3]); approved=body.get("approved") is True
                with db() as conn:
                    cur=conn.execute("UPDATE agent_approvals SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",("approved" if approved else "denied",approval_id))
                if not cur.rowcount:return self.send_json(404,{"error":"Ожидающее подтверждение не найдено"})
                return self.send_json(200,{"updated":True,"approved":approved})
            if path == "/api/ai/connections":
                try:
                    connection_id = save_ai_connection(body.get("provider"), body.get("label"), body.get("base_url"), body.get("model"), {"api_key":body.get("api_key", "")})
                except (RuntimeError, OSError) as exc:
                    return self.send_json(502, {"error": str(exc)[:300]})
                return self.send_json(201, {"id":connection_id,"saved":True})
            if path == "/api/ai/codex/auth/start":
                global CODEX_OAUTH_PENDING, CODEX_OAUTH_RESULT, CODEX_HOST_ID
                try:
                    start_codex_callback()
                except OSError as exc:
                    return self.send_json(409, {"error": f"Не удалось запустить OAuth callback на 127.0.0.1:1455: {str(exc)[:160]}"})
                with db() as conn:
                    row = conn.execute("SELECT value_enc FROM app_settings WHERE key='CODEX_HOST_ID'").fetchone()
                    if row:
                        CODEX_HOST_ID = cipher().decrypt(row["value_enc"].encode()).decode()
                    else:
                        CODEX_HOST_ID = "urn:uuid:" + str(__import__('uuid').uuid4())
                        encrypted_id = cipher().encrypt(CODEX_HOST_ID.encode()).decode()
                        conn.execute("INSERT INTO app_settings(key,value_enc) VALUES('CODEX_HOST_ID',?)", (encrypted_id,))
                state, nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(48)
                challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
                record = _codex_record()
                client_id = record["config"].get("client_id") if record else "dynamic_agent_client"
                params = {"client_id": client_id, "response_type":"code", "redirect_uri":CODEX_REDIRECT_URI, "scope":"openid profile email offline_access resource.invoke chatgpt.tokens.use.direct", "resource":"https://api.openai.com/v1", "state":state, "nonce":nonce, "code_challenge_method":"S256", "code_challenge":challenge, "ext_agent_host_id":CODEX_HOST_ID}
                if client_id == "dynamic_agent_client":
                    params["agent_name_hint"] = "Remna Control"
                elif record and record["config"].get("id_token"):
                    params["id_token_hint"] = record["config"]["id_token"]
                    if record["config"].get("email"):
                        params["login_hint"] = record["config"]["email"]
                with CODEX_OAUTH_LOCK:
                    CODEX_OAUTH_PENDING = {"state":state,"nonce":nonce,"verifier":verifier,"client_id":client_id,"host_id":CODEX_HOST_ID,"created":time.time()}
                    CODEX_OAUTH_RESULT = {"status":"pending"}
                return self.send_json(200, {"url":"https://auth.openai.com/api/accounts/authorize?" + urllib.parse.urlencode(params)})
            if len(parts) == 4 and parts[:3] == ["api", "ai", "connections"] and parts[3].isdigit() and parts[3] != "test":
                item = get_ai_connection(int(parts[3]))
                if not item:
                    return self.send_json(404, {"error":"Подключение не найдено"})
                try:
                    result = test_ai_connection(item)
                    return self.send_json(200, result)
                except Exception as exc:
                    return self.send_json(502, {"ok":False,"message":f"{type(exc).__name__}: {str(exc)[:240]}"})
            if len(parts) == 5 and parts[:3] == ["api", "ai", "connections"] and parts[4] == "test" and parts[3].isdigit():
                item = get_ai_connection(int(parts[3]))
                if not item:
                    return self.send_json(404, {"error":"Подключение не найдено"})
                try:
                    return self.send_json(200, test_ai_connection(item))
                except Exception as exc:
                    return self.send_json(502, {"ok":False,"message":f"{type(exc).__name__}: {str(exc)[:240]}"})
            if path == "/api/tspu/check":
                try:
                    result = cheburcheck_check(body.get("target", ""))
                    return self.send_json(200, result)
                except ValueError as exc:
                    return self.send_json(400, {"error": f"Укажи корректный IP-адрес: {exc}"})
                except Exception as exc:
                    return self.send_json(502, {"error": f"Ошибка Cheburcheck: {type(exc).__name__}: {str(exc)[:240]}"})
            api_path = remnawave_api_path(path)
            if api_path and ((api_path in {"/nodes", "/hosts", "/config-profiles"}) or re.fullmatch(r"/nodes/[a-fA-F0-9-]{1,64}/actions/(?:enable|disable|restart)", api_path)):
                try:
                    status, data = remnawave_request("POST", api_path, body)
                    return self.send_json(200 if status == 204 else status, data if data is not None else {"ok": status < 300})
                except Exception as exc:
                    return self.send_json(502, {"error": f"Remnawave: {type(exc).__name__}: {str(exc)[:240]}"})
            if len(parts) == 4 and parts[:2] == ["api", "servers"] and parts[2].isdigit() and parts[3] == "terminal-token":
                server = get_server(int(parts[2]))
                if not server:
                    return self.send_json(404, {"error": "Сервер не найден"})
                if not server["ssh_host_key"]:
                    return self.send_json(409, {"error": "Сначала выполни проверку SSH и подтверди host key"})
                token = secrets.token_urlsafe(32)
                columns = max(40, min(int(body.get("columns", 100)), 300))
                rows = max(10, min(int(body.get("rows", 28)), 120))
                with TERMINAL_TOKENS_LOCK:
                    now = time.time()
                    for old_token in [key for key, value in TERMINAL_TOKENS.items() if value["expires"] < now]:
                        TERMINAL_TOKENS.pop(old_token, None)
                    TERMINAL_TOKENS[token] = {"server_id": server["id"], "columns": columns, "rows": rows,
                                              "expires": now + 60, "session": self.panel_session, "origin": self.browser_origin}
                return self.send_json(200, {"token": token, "expires_in": 60, "port": None if self.is_public else WEBSOCKET_PORT})
            if len(parts) == 5 and parts[:2] == ["api", "servers"] and parts[2].isdigit() and parts[3:] == ["ssh", "trust"]:
                server = get_server(int(parts[2]))
                if not server:
                    return self.send_json(404, {"error": "Сервер не найден"})
                key_type, key_b64, fingerprint = fetch_host_key(server)
                if body.get("fingerprint") != fingerprint:
                    return self.send_json(409, {"error": "Отпечаток изменился. Запусти SSH-проверку ещё раз."})
                with db() as conn:
                    conn.execute("UPDATE servers SET ssh_host_key=? WHERE id=?", (f"{key_type} {key_b64}", server["id"]))
                return self.send_json(200, {"trusted": True})
            if len(parts) == 5 and parts[:2] == ["api", "servers"] and parts[2].isdigit() and parts[3:] == ["ssh", "exec"]:
                server = get_server(int(parts[2]))
                if not server:
                    return self.send_json(404, {"error": "Сервер не найден"})
                command = str(body.get("command", ""))
                timeout = max(1, min(int(body.get("timeout", 60)), 300))
                if not command.strip() or len(command) > 16000:
                    return self.send_json(400, {"error": "Команда должна быть от 1 до 16000 символов"})
                try:
                    result = run_remote_command(server, command, timeout)
                    with db() as conn:
                        cur = conn.execute("INSERT INTO jobs(server_id,command,exit_code) VALUES(?,?,?)", (server["id"], command[:16000], result["exit_code"]))
                        result["job_id"] = cur.lastrowid
                    return self.send_json(200, result)
                except ValueError as exc:
                    reason = str(exc)
                    code = 409 if reason.startswith("HOST_KEY_") else 400
                    return self.send_json(code, {"error": reason})
                except paramiko.AuthenticationException:
                    return self.send_json(401, {"error": "SSH login/password rejected"})
                except Exception as exc:
                    return self.send_json(502, {"error": f"SSH execution failed: {type(exc).__name__}: {str(exc)[:180]}"})
            if path != "/api/servers":
                return self.send_json(404, {"error": "not found"})
            name, address = str(body.get("name", "")).strip(), str(body.get("address", "")).strip()
            parsed = urlsplit(address if "://" in address else "")
            if parsed.scheme in {"http", "https"} and parsed.hostname:
                address = parsed.hostname
            address = address.strip().strip("/")
            if not address or "/" in address or " " in address:
                raise ValueError("Укажи только IP-адрес или домен, без https:// и пути")
            role = str(body.get("role", "node"))
            port = int(body.get("ssh_port", 22))
            ssh_user = str(body.get("ssh_user", "")).strip()
            auth_method = str(body.get("ssh_auth_method", "password"))
            ssh_password = str(body.get("ssh_password", ""))
            private_key = str(body.get("ssh_private_key", ""))
            key_passphrase = str(body.get("ssh_key_passphrase", ""))
            notes = str(body.get("notes", "")).strip()
            if not name or not address or not ssh_user or role not in {"panel", "node", "other"} or auth_method not in {"password", "key"} or not 1 <= port <= 65535:
                raise ValueError("Проверь название, адрес, роль, SSH-порт, логин и способ входа")
            if auth_method == "password" and not ssh_password:
                raise ValueError("Укажи SSH-пароль")
            if auth_method == "key" and not private_key:
                raise ValueError("Вставь приватный SSH-ключ OpenSSH")
            crypt = cipher()
            password_enc = crypt.encrypt(ssh_password.encode()).decode() if ssh_password else ""
            private_key_enc = crypt.encrypt(private_key.encode()).decode() if private_key else ""
            passphrase_enc = crypt.encrypt(key_passphrase.encode()).decode() if key_passphrase else ""
            with db() as conn:
                cur = conn.execute("INSERT INTO servers(name,address,role,ssh_port,ssh_user,ssh_password_enc,ssh_host_key,notes,ssh_auth_method,ssh_private_key_enc,ssh_key_passphrase_enc) VALUES(?,?,?,?,?,?, '', ?,?,?,?)", (name,address,role,port,ssh_user,password_enc,notes,auth_method,private_key_enc,passphrase_enc))
                row = conn.execute("SELECT * FROM servers WHERE id=?", (cur.lastrowid,)).fetchone()
            result = dict(row)
            result.pop("ssh_password_enc", None)
            result.pop("ssh_private_key_enc", None)
            result.pop("ssh_key_passphrase_enc", None)
            return self.send_json(201, result)
        except (ValueError, json.JSONDecodeError) as exc:
            return self.send_json(400, {"error": str(exc)})

    def do_PATCH(self):
        path = urlparse(self.path).path
        api_path = remnawave_api_path(path)
        if api_path not in {"/nodes", "/hosts", "/config-profiles"}:
            return self.send_json(404, {"error": "not found"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            status, data = remnawave_request("PATCH", api_path, body)
            return self.send_json(200 if status == 204 else status, data if data is not None else {"ok": status < 300})
        except (ValueError, json.JSONDecodeError) as exc:
            return self.send_json(400, {"error": str(exc)})
        except Exception as exc:
            return self.send_json(502, {"error": f"Remnawave: {type(exc).__name__}: {str(exc)[:240]}"})

    def do_PUT(self):
        request_path = urlparse(self.path).path
        ai_parts = request_path.strip("/").split("/")
        if request_path == "/api/ai/codex/model":
            try:
                body=json.loads(self.rfile.read(int(self.headers.get("Content-Length","0"))))
                model=str(body.get("model","")).strip()[:200]
                record=_codex_record()
                if not record or not record["config"].get("refresh_token"): return self.send_json(409,{"error":"Сначала подключи Codex"})
                config=record["config"]; config["selected_model"]=model; _save_codex(config)
                return self.send_json(200,{"saved":True,"model":model})
            except (ValueError,json.JSONDecodeError) as exc:
                return self.send_json(400,{"error":str(exc)})
        if len(ai_parts) == 4 and ai_parts[:3] == ["api", "ai", "connections"] and ai_parts[3].isdigit():
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                connection_id = save_ai_connection(body.get("provider"), body.get("label"), body.get("base_url"), body.get("model"), {"api_key":body.get("api_key", "")}, int(ai_parts[3]))
                return self.send_json(200, {"id":connection_id,"saved":True})
            except (ValueError, json.JSONDecodeError) as exc:
                return self.send_json(400, {"error":str(exc)})
            except (RuntimeError, OSError) as exc:
                return self.send_json(502, {"error":str(exc)[:300]})
        if request_path == "/api/settings":
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                values = {}
                mapping = {"remnawave_url":"REMNAWAVE_URL", "remnawave_token":"REMNAWAVE_TOKEN", "egames_cookie":"EGAMES_COOKIE", "cheburcheck_token":"CHEBURCHECK_TOKEN", "cloudflare_api_token":"CLOUDFLARE_API_TOKEN", "vpn_interface":"VPN_INTERFACE"}
                for field, key in mapping.items():
                    if field in body and body[field] is not None:
                        values[key] = body[field]
                for checkbox, key in (("clear_remnawave_token", "REMNAWAVE_TOKEN"), ("clear_egames_cookie", "EGAMES_COOKIE"), ("clear_cheburcheck_token", "CHEBURCHECK_TOKEN"), ("clear_cloudflare_api_token", "CLOUDFLARE_API_TOKEN")):
                    if body.get(checkbox):
                        values[key] = ""
                update_app_settings(values)
                return self.send_json(200, {"saved": True})
            except (ValueError, json.JSONDecodeError) as exc:
                return self.send_json(400, {"error": str(exc)})
        parts = request_path.strip("/").split("/")
        if len(parts) != 4 or parts[:2] != ["api", "servers"] or not parts[2].isdigit() or parts[3] != "credentials":
            return self.send_json(404, {"error": "not found"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            server = get_server(int(parts[2]))
            if not server:
                return self.send_json(404, {"error": "Сервер не найден"})
            method = str(body.get("ssh_auth_method", server["ssh_auth_method"]))
            username = str(body.get("ssh_user", server["ssh_user"])).strip()
            password = str(body.get("ssh_password", ""))
            private_key = str(body.get("ssh_private_key", ""))
            passphrase = str(body.get("ssh_key_passphrase", ""))
            if method not in {"password", "key"} or not username:
                raise ValueError("Проверь способ входа и SSH-логин")
            crypt = cipher()
            password_enc = server["ssh_password_enc"]
            key_enc = server["ssh_private_key_enc"]
            passphrase_enc = server["ssh_key_passphrase_enc"]
            if method == "password":
                if password:
                    password_enc = crypt.encrypt(password.encode()).decode()
                elif server["ssh_auth_method"] != "password" or not password_enc:
                    raise ValueError("Укажи SSH-пароль")
                key_enc, passphrase_enc = "", ""
            else:
                if private_key:
                    key_enc = crypt.encrypt(private_key.encode()).decode()
                elif server["ssh_auth_method"] != "key" or not key_enc:
                    raise ValueError("Вставь приватный SSH-ключ OpenSSH")
                if passphrase:
                    passphrase_enc = crypt.encrypt(passphrase.encode()).decode()
                elif server["ssh_auth_method"] != "key":
                    passphrase_enc = ""
                password_enc = ""
            with db() as conn:
                conn.execute("UPDATE servers SET ssh_user=?,ssh_auth_method=?,ssh_password_enc=?,ssh_private_key_enc=?,ssh_key_passphrase_enc=? WHERE id=?",
                             (username,method,password_enc,key_enc,passphrase_enc,server["id"]))
            return self.send_json(200, {"updated": True, "ssh_user": username, "ssh_auth_method": method})
        except (ValueError, json.JSONDecodeError) as exc:
            return self.send_json(400, {"error": str(exc)})

    def do_DELETE(self):
        path = urlparse(self.path).path
        chat_path = re.fullmatch(r"/api/agent/chats/(\d{1,12})", path)
        if chat_path:
            import agent_runtime
            try:
                deleted = agent_runtime.delete_chat(int(chat_path[1]))
            except ValueError as exc:
                return self.send_json(409, {"error": str(exc)})
            return self.send_json(200, {"deleted": True}) if deleted else self.send_json(404, {"error": "Чат не найден"})
        if path == "/api/ai/codex":
            with db() as conn:
                conn.execute("DELETE FROM ai_connections WHERE provider='codex'")
            with CODEX_OAUTH_LOCK:
                global CODEX_OAUTH_RESULT
                CODEX_OAUTH_RESULT = {"status":"idle"}
            return self.send_json(200, {"deleted":True})
        ai_parts = path.strip("/").split("/")
        if len(ai_parts) == 4 and ai_parts[:3] == ["api", "ai", "connections"] and ai_parts[3].isdigit():
            with db() as conn:
                cur = conn.execute("DELETE FROM ai_connections WHERE id=? AND provider!='codex'", (int(ai_parts[3]),))
            return self.send_json(200 if cur.rowcount else 404, {"deleted":bool(cur.rowcount)})
        api_path = remnawave_api_path(path)
        if api_path and api_path.split("/")[1] in {"nodes", "hosts", "config-profiles"} and len(api_path.split("/")) == 3:
            try:
                status, data = remnawave_request("DELETE", api_path)
                return self.send_json(200 if status == 204 else status, data if data is not None else {"ok": status < 300})
            except Exception as exc:
                return self.send_json(502, {"error": f"Remnawave: {type(exc).__name__}: {str(exc)[:240]}"})
        bits = path.strip("/").split("/")
        if len(bits) != 3 or bits[:2] != ["api", "servers"] or not bits[2].isdigit():
            return self.send_json(404, {"error": "not found"})
        with db() as conn:
            cur = conn.execute("DELETE FROM servers WHERE id=?", (int(bits[2]),))
        return self.send_json(200 if cur.rowcount else 404, {"deleted": bool(cur.rowcount)})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    sys.modules.setdefault("server", sys.modules[__name__])
    load_env()
    public_panel_origin()
    panel_auth.initialize(DB)
    init_app_settings()
    with db() as conn:
        conn.execute("UPDATE agent_tasks SET status='stopped',updated_at=CURRENT_TIMESTAMP WHERE status='stopping'")
        conn.execute("""UPDATE agent_tasks SET status='error',error='Панель перезапустилась. Отправь сообщение, чтобы продолжить чат.'
                        WHERE status IN ('queued','running','waiting_approval')""")
        conn.execute("UPDATE agent_approvals SET status='expired' WHERE status='pending'")
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8765"))
    print(f"Remna Control: http://{host}:{port}")
    threading.Thread(target=start_websocket_server, name="ssh-websocket", daemon=True).start()
    threading.Thread(target=start_vpn_proxy, name="vpn-connect-proxy", daemon=True).start()
    threading.Thread(target=initialize_ai_catalogs, name="ai-model-catalogs", daemon=True).start()
    ThreadingHTTPServer((host, port), Handler).serve_forever()
