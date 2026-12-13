"""Operations for the Yandex Cloud and VK Cloud CDN integrations."""

import base64
import hashlib
import json
import re
import ssl
import threading
import time
from urllib.parse import urlencode, urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import provisioning
import server as core

PROVIDERS = {"yandex": "Yandex Cloud CDN", "vk": "VK Cloud CDN"}
YC_CDN = "https://cdn.api.cloud.yandex.net/cdn/v1"
YC_CM = "https://certificate-manager.api.cloud.yandex.net/certificate-manager/v1/certificates"
YC_IAM = "https://iam.api.cloud.yandex.net/iam/v1/tokens"
YC_OPERATIONS = "https://operation.api.cloud.yandex.net/operations"
VK_IDENTITY = "https://msk.cloud.vk.ru/infra/identity/v3/auth/tokens"
# Serialize changes per provider to prevent duplicate local attempts.
CHANGE_LOCKS = {provider: threading.Lock() for provider in PROVIDERS}
DNS_LOCK = threading.Lock()


class APIError(RuntimeError):
    def __init__(self, host, status):
        self.status = status
        super().__init__(f"{host}: HTTP {status}")


def provider_name(provider):
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError("Выбери Yandex Cloud CDN или VK Cloud CDN")
    return PROVIDERS[provider]


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value):
        raise ValueError("Некорректный идентификатор облачного ресурса")
    return value


def _domain(value):
    if not isinstance(value, str):
        raise ValueError("Нужно полное доменное имя")
    return provisioning._domain(value.strip())


def connection(provider, required=True):
    label = provider_name(provider)
    with core.db() as conn:
        row = conn.execute("SELECT value_enc FROM app_settings WHERE key=?", (f"CDN_CONNECTION_{provider}",)).fetchone()
    if row:
        return json.loads(core.cipher().decrypt(row["value_enc"].encode()))
    if required:
        raise ValueError(f"Подключи {label} в разделе «Подключения»")
    return None


def connection_info(provider):
    config = connection(provider, False)
    keys = ("folder_id",) if provider == "yandex" else ("project_id", "region", "delivery_target")
    return {"configured": config is not None, **{key: config.get(key, "") for key in keys if config}}


def _request(method, url, *, headers=None, body=None, query=None, empty=False):
    parsed = urlsplit(url)
    target = parsed.path + ("?" + urlencode(query) if query else "")
    request_headers = {"Accept": "application/json", **(headers or {})}
    payload = None
    if body is not None:
        request_headers["Content-Type"] = "application/json"
        payload = json.dumps(body).encode()
    conn = core.RoutedHTTPSConnection(parsed.hostname, 443, timeout=16, context=ssl.create_default_context())
    try:
        conn.request(method, target, payload, request_headers)
        response = conn.getresponse()
        raw = response.read(2_000_001)
        if not 200 <= response.status < 300:
            raise APIError(parsed.hostname, response.status)
        if len(raw) > 2_000_000:
            raise RuntimeError("Ответ облачного API слишком большой")
        if not raw and empty:
            return {}, response.headers
        try:
            return json.loads(raw), response.headers
        except ValueError as exc:
            raise RuntimeError("Облачный API вернул не JSON") from exc
    finally:
        conn.close()


def _text(data, key, limit=512, default=""):
    value = data.get(key, default)
    if not isinstance(value, str) or not (value := value.strip()) or len(value) > limit or any(ord(char) < 32 for char in value):
        raise ValueError(f"Заполни поле {key}")
    return value


def _password(data):
    value = data.get("password")
    if not isinstance(value, str) or not value or len(value) > 512 or any(ord(char) < 32 for char in value):
        raise ValueError("Укажи пароль доступа по API VK Cloud")
    return value


def _rsa_key(value):
    if not isinstance(value, str) or len(value) > 12000:
        raise ValueError("Некорректный приватный ключ сервисного аккаунта")
    match = re.search(r"-----BEGIN (?:RSA )?PRIVATE KEY-----", value)
    if not match:
        raise ValueError("В JSON нет приватного ключа сервисного аккаунта")
    try:
        key = serialization.load_pem_private_key(value[match.start():].encode(), password=None)
    except (ValueError, TypeError) as exc:
        raise ValueError("Некорректный приватный ключ сервисного аккаунта") from exc
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("Для авторизованного ключа Yandex нужен RSA")
    return key


def _encoded(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=")


def _iam_token(config):
    now = int(time.time())
    header = {"alg": "PS256", "typ": "JWT", "kid": config["key_id"]}
    claims = {"iss": config["service_account_id"], "aud": YC_IAM, "iat": now, "exp": now + 300}
    message = b".".join(_encoded(json.dumps(part).encode()) for part in (header, claims))
    signature = _rsa_key(config["private_key"]).sign(
        message, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256()
    )
    data, _ = _request("POST", YC_IAM, body={"jwt": (message + b"." + _encoded(signature)).decode()})
    if not isinstance(data.get("iamToken"), str):
        raise RuntimeError("Yandex IAM не вернул токен")
    return data["iamToken"]


def _catalog_url(catalog, region):
    for service in catalog:
        if service.get("type") != "cdn":
            continue
        for endpoint in service.get("endpoints", []):
            if endpoint.get("interface") != "public" or region not in (endpoint.get("region"), endpoint.get("region_id")):
                continue
            url = endpoint.get("url", "")
            parsed = urlsplit(url)
            host = parsed.hostname or ""
            permitted = (".cloud.vk.ru", ".cloud.vk.com", ".cloud.vk.kz", ".mcs.mail.ru", ".vkcloud.ru")
            if parsed.scheme == "https" and host.endswith(permitted) and parsed.netloc in {host, f"{host}:443"} and not (
                parsed.query or parsed.fragment or ".." in parsed.path.split("/")
            ):
                return url.rstrip("/")
    raise RuntimeError("В каталоге VK Cloud нет публичного CDN API для выбранного региона")


def _vk_session(config):
    user = {"name": config["username"], "password": config["password"], "domain": {"name": "users"}}
    body = {"auth": {"identity": {"methods": ["password"], "password": {"user": user}},
                     "scope": {"project": {"id": config["project_id"]}}}}
    data, headers = _request("POST", VK_IDENTITY, body=body)
    token = headers.get("X-Subject-Token")
    if not token:
        raise RuntimeError("VK Cloud Identity не вернул токен")
    return _catalog_url(data.get("token", {}).get("catalog", []), config["region"]), token


def _client(provider, config=None):
    config = config or connection(provider)
    if provider == "yandex":
        return YC_CDN, {"Authorization": f"Bearer {_iam_token(config)}"}, config
    endpoint, token = _vk_session(config)
    return f"{endpoint}/projects/{config['project_id']}", {"X-Auth-Token": token}, config


def _collection(base, headers, key, query=None):
    params = dict(query or {})
    while True:
        data, _ = _request("GET", base, headers=headers, query=params)
        if isinstance(data, list):
            yield from data
            return
        if not isinstance(data, dict):
            raise RuntimeError("Неожиданный формат списка CDN")
        items = data.get(key, data.get("results", data.get("items", [])))
        if not isinstance(items, list):
            raise RuntimeError("Неожиданный формат списка CDN")
        yield from items
        page = data.get("nextPageToken")
        if not page:
            return
        if page == params.get("pageToken"):
            raise RuntimeError("API повторил страницу списка")
        params["pageToken"] = page


def configure(provider, data):
    provider_name(provider)
    if not isinstance(data, dict):
        raise ValueError("Ожидаются параметры подключения")
    if provider == "yandex":
        authorized = data.get("authorized_key")
        if not isinstance(authorized, str) or len(authorized) > 20000:
            raise ValueError("Вставь JSON авторизованного ключа сервисного аккаунта")
        try:
            key = json.loads(authorized)
            if not isinstance(key, dict):
                raise ValueError()
        except ValueError as exc:
            raise ValueError("Нужен JSON авторизованного ключа сервисного аккаунта") from exc
        config = {"folder_id": _identifier(data.get("folder_id")),
                  "service_account_id": _identifier(key.get("service_account_id")),
                  "key_id": _identifier(key.get("id")), "private_key": key.get("private_key")}
        _rsa_key(config["private_key"])
        base, headers, _ = _client(provider, config)
        _request("GET", base + "/resources", headers=headers, query={"folderId": config["folder_id"], "pageSize": 1})
    else:
        config = {"project_id": _identifier(data.get("project_id")),
                  "username": _text(data, "username"), "password": _password(data),
                  "region": _identifier(data.get("region") or "RegionOne"),
                  "delivery_target": _domain(data["delivery_target"]) if data.get("delivery_target") else ""}
        base, headers, _ = _client(provider, config)
        _request("GET", base + "/originGroups", headers=headers)
        _request("GET", base + "/resources", headers=headers)
    # Store only after a successful authenticated check.
    encrypted = core.cipher().encrypt(json.dumps(config).encode()).decode()
    with CHANGE_LOCKS[provider], core.db() as conn:
        conn.execute("""INSERT INTO app_settings(key,value_enc) VALUES(?,?)
                      ON CONFLICT(key) DO UPDATE SET value_enc=excluded.value_enc,updated_at=CURRENT_TIMESTAMP""",
                     (f"CDN_CONNECTION_{provider}", encrypted))
    return connection_info(provider)


def disconnect(provider):
    provider_name(provider)
    with CHANGE_LOCKS[provider], core.db() as conn:
        conn.execute("DELETE FROM app_settings WHERE key=?", (f"CDN_CONNECTION_{provider}",))


def connection_marker(provider, config):
    return {"project": config["folder_id" if provider == "yandex" else "project_id"],
            "region": config.get("region", ""),
            "delivery_target": config.get("delivery_target", "")}


def _resource(provider, raw, config):
    result = {
        "id": str(raw["id"]), "domain": raw.get("cname"), "active": raw.get("active"),
        "origin_group_id": raw.get("originGroupId", raw.get("originGroup")),
        "origin_protocol": raw.get("originProtocol"), "status": raw.get("status"),
        "edge_cname": raw.get("providerCname") or raw.get("cnameTarget") or raw.get("cname_target") or config.get("delivery_target"),
    }
    if provider == "yandex":
        cert = raw.get("sslCertificate") or {}
        result["certificate_id"] = ((cert.get("data") or {}).get("cm") or {}).get("id")
        result["tls_status"] = cert.get("status")
    else:
        result["tls_enabled"] = bool(raw.get("sslEnabled"))
        result["letsencrypt_enabled"] = bool(raw.get("ssl_le_enabled"))
    return result


def _operation(data):
    if data.get("error"):
        raise RuntimeError(f"Yandex Cloud отклонил операцию (код {data['error'].get('code', 'unknown')})")
    result = {"operation_id": data["id"], "done": data.get("done") is True}
    for obj in (data.get("response") or {}, data.get("metadata") or {}):
        for key in ("resourceId", "certificateId", "id"):
            if obj.get(key):
                result["result_id"] = str(obj[key])
                break
        if "result_id" in result:
            break
    return result


def _certificate(raw):
    return {
        "id": raw["id"], "domains": raw.get("domains", []), "status": raw.get("status"),
        "dns_challenges": [{key: item["dnsChallenge"].get(key) for key in ("name", "type", "value")}
                           for item in raw.get("challenges", []) if item.get("dnsChallenge")],
    }


def _find_certificate(headers, config, domain):
    for item in _collection(YC_CM, headers, "certificates", {"folderId": config["folder_id"], "pageSize": 100}):
        if domain in item.get("domains", []) and item.get("status") in {"ISSUED", "VALIDATING", "RENEWING"}:
            return item
    return None


def _find_resource(base, headers, config, domain, provider):
    query = {"folderId": config["folder_id"], "pageSize": 100} if provider == "yandex" else None
    for item in _collection(base + "/resources", headers, "resources", query):
        if str(item.get("cname", "")).lower().rstrip(".") == domain and not item.get("deleted"):
            return item
    return None


def _vk_certificate_status(base, headers, resource_id):
    try:
        status, _ = _request("GET", f"{base}/resources/{resource_id}/ssl/le/status", headers=headers)
    except APIError as exc:
        if exc.status != 404:
            raise
        return None
    return {"processing": status.get("active") is True,
            "attempts": [item.get("status") for item in status.get("statuses", [])]}


def inspect(args):
    provider = args["provider"]
    base, headers, config = _client(provider)
    kind = args.get("kind", "resource")
    if kind == "operation" and provider == "yandex":
        data, _ = _request("GET", f"{YC_OPERATIONS}/{_identifier(args.get('id'))}", headers=headers)
        return _operation(data)
    if kind == "certificate" and provider == "vk":
        resource_id = _identifier(args.get("id"))
        raw, _ = _request("GET", f"{base}/resources/{resource_id}", headers=headers)
        return {"found": True, **_resource(provider, raw, config),
                "certificate_request": _vk_certificate_status(base, headers, resource_id)}
    if kind == "certificate" and provider == "yandex":
        cert_id = args.get("id")
        if not cert_id:
            found = _find_certificate(headers, config, _domain(args.get("domain")))
            if not found:
                return {"found": False}
            cert_id = found["id"]
        raw, _ = _request("GET", f"{YC_CM}/{_identifier(cert_id)}", headers=headers, query={"view": "FULL"})
        if raw.get("folderId") != config["folder_id"]:
            raise ValueError("Сертификат принадлежит другому каталогу")
        return {"found": True, **_certificate(raw)}
    if kind == "resource":
        if args.get("id"):
            raw, _ = _request("GET", f"{base}/resources/{_identifier(args['id'])}", headers=headers)
            if provider == "yandex" and raw.get("folderId") != config["folder_id"]:
                raise ValueError("Ресурс принадлежит другому каталогу")
        else:
            raw = _find_resource(base, headers, config, _domain(args.get("domain")), provider)
        if raw is None:
            return {"found": False}
        result = _resource(provider, raw, config)
        group_id = result["origin_group_id"]
        if group_id:
            path = f"{base}/originGroups/{_identifier(str(group_id))}"
            group_query = {"folderId": config["folder_id"]} if provider == "yandex" else None
            group, _ = _request("GET", path, headers=headers, query=group_query)
            result["origins"] = [item["source"] for item in group.get("origins", []) if item.get("enabled")]
        if provider == "yandex" and not result["edge_cname"]:
            cname, _ = _request("GET", f"{base}/cname/{config['folder_id']}", headers=headers)
            result["edge_cname"] = cname.get("cname")
        return {"found": True, **result}
    raise ValueError("Операция просмотра недоступна для выбранного провайдера")


def plan(args):
    provider = args["provider"]
    config = connection(provider)
    action = args["operation"]
    domain = _domain(args.get("domain"))
    if action not in {"create_resource", "request_certificate"}:
        raise ValueError("Неизвестная операция CDN")
    payload = {"provider": provider, "operation": action, "domain": domain, **connection_marker(provider, config)}
    if action == "create_resource":
        payload["origin"] = _domain(args.get("origin"))
        if payload["origin"] == domain:
            raise ValueError("Укажи разные домены для CDN и origin")
        if provider == "yandex":
            payload["certificate_id"] = _identifier(args.get("certificate_id"))
    if provider == "vk" and action == "request_certificate":
        payload["resource_id"] = _identifier(args.get("resource_id"))
    return payload


def execute(payload):
    provider = payload["provider"]
    with CHANGE_LOCKS[provider]:
        base, headers, config = _client(provider)
        if any(payload[key] != value for key, value in connection_marker(provider, config).items()):
            raise ValueError("Подключение CDN сменилось после подтверждения. Сформируй новый запрос.")
        domain = payload["domain"]
        if payload["operation"] == "request_certificate":
            if provider == "yandex":
                existing = _find_certificate(headers, config, domain)
                if existing:
                    return {"already_configured": True, **_certificate(existing)}
                name = "remna-" + hashlib.sha256(domain.encode()).hexdigest()[:24]
                data, _ = _request("POST", YC_CM + "/requestNew", headers=headers, body={
                    "folderId": config["folder_id"], "name": name, "domains": [domain],
                    "challengeType": "DNS", "provider": "LETS_ENCRYPT",
                })
                return _operation(data)
            resource_id = payload["resource_id"]
            raw, _ = _request("GET", f"{base}/resources/{resource_id}", headers=headers)
            if raw.get("cname") != domain:
                raise ValueError("Ресурс VK Cloud относится к другому домену")
            if raw.get("sslEnabled") or raw.get("ssl_le_enabled"):
                return {"already_configured": True, **_resource(provider, raw, config)}
            status = _vk_certificate_status(base, headers, resource_id)
            if status and status["processing"]:
                return {"already_configured": True, "resource_id": resource_id, "status": "certificate_pending"}
            _request("POST", f"{base}/resources/{resource_id}/ssl/le/issue", headers=headers, empty=True)
            return {"resource_id": resource_id, "status": "certificate_requested"}

        existing = _find_resource(base, headers, config, domain, provider)
        if existing:
            return {"already_configured": True, **_resource(provider, existing, config)}
        origin = payload["origin"]
        if provider == "yandex":
            cert_id = payload["certificate_id"]
            cert, _ = _request("GET", f"{YC_CM}/{cert_id}", headers=headers, query={"view": "BASIC"})
            if cert.get("status") != "ISSUED" or cert.get("folderId") != config["folder_id"] or domain not in cert.get("domains", []):
                raise ValueError("Выбери выпущенный сертификат Certificate Manager для этого домена и каталога")
            data, _ = _request("POST", base + "/resources", headers=headers, body={
                "folderId": config["folder_id"], "cname": domain, "origin": {"originSource": origin},
                "originProtocol": "HTTPS", "active": True,
                "options": {"disableCache": {"enabled": True, "value": True},
                            "hostOptions": {"host": {"enabled": True, "value": origin}},
                            "queryParamsOptions": {"ignoreQueryString": {"enabled": True, "value": False}}},
                "sslCertificate": {"type": "CM", "data": {"cm": {"id": cert_id}}},
            })
            return _operation(data)

        group_name = "remna-" + hashlib.sha256(domain.encode()).hexdigest()[:24]
        group_url = base + "/originGroups"
        group = next((item for item in _collection(group_url, headers, "originGroups") if item.get("name") == group_name), None)
        if group is None:
            group, _ = _request("POST", group_url, headers=headers, body={
                "name": group_name, "useNext": False, "origins": [{"source": origin, "enabled": True, "backup": False}],
            })
        elif [entry.get("source") for entry in group.get("origins", []) if entry.get("enabled")] != [origin]:
            raise ValueError("Существующая группа VK Cloud содержит другой origin")
        data, _ = _request("POST", base + "/resources", headers=headers, body={
            "cname": domain, "active": True, "originGroup": int(group["id"]), "originProtocol": "HTTPS",
            "options": {"hostHeader": {"enabled": True, "value": origin},
                        "ignoreQueryString": {"enabled": True, "value": False},
                        "edge_cache_settings": {"enabled": True, "value": "0s", "custom_values": {"any": "0s"}}},
        })
        return _resource(provider, data, config)


def dns_plan(args):
    kind = args["type"]
    if kind not in {"CNAME", "TXT"}:
        raise ValueError("Можно создать CNAME или TXT для CDN")
    name = str(args["name"]).strip().lower().rstrip(".")
    if name.startswith("_acme-challenge."):
        name = "_acme-challenge." + _domain(name.removeprefix("_acme-challenge."))
    else:
        name = _domain(name)
    if kind == "TXT":
        if not name.startswith("_acme-challenge.") or not isinstance(args["target"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,253}", args["target"]):
            raise ValueError("TXT используется для проверки домена ACME")
        target = args["target"]
    else:
        target = _domain(args["target"])
        if target == name:
            raise ValueError("CNAME не может ссылаться на сам себя")
    zones = [zone for zone in core.cloudflare_list_zones() if zone["status"] == "active" and name.endswith("." + zone["name"])]
    if not zones:
        raise ValueError("Нужен поддомен в активной зоне Cloudflare")
    zone = max(zones, key=lambda item: len(item["name"]))
    return {"zone_id": zone["id"], "name": name, "type": kind, "content": target, "ttl": 1}


def dns_read(plan):
    records = [row for row in core.cloudflare_list_dns_records(plan["zone_id"], plan["name"])
               if row.get("name", "").lower() == plan["name"]]
    for record in records:
        content = str(record.get("content") or "")
        equivalent = content.lower().rstrip(".") == plan["content"] if plan["type"] == "CNAME" else content.strip('"') == plan["content"]
        if record.get("type") == plan["type"] and equivalent and not record.get("proxied"):
            return {"already_configured": True, **plan}
    if records:
        raise ValueError(f"Для {plan['name']} уже есть другая запись. Проверь конфликт DNS.")
    return None


def dns_create(plan):
    with DNS_LOCK:
        existing = dns_read(plan)
        if existing:
            return existing
        body = {key: plan[key] for key in ("type", "name", "content", "ttl")}
        if plan["type"] == "CNAME":
            body["proxied"] = False
        response = core.cloudflare_request("POST", f"/zones/{plan['zone_id']}/dns_records", payload=body)
        return {**plan, "id": response["result"]["id"]}
