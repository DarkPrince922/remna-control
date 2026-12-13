"""Section and schema lookup for versioned Remnawave contracts."""

from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import re

import server as core


REFERENCE_DIR = Path(__file__).resolve().parent / "skills" / "remnawave-ops" / "references"
DOCUMENTATION = "https://docs.rw/api/"
SCHEMA_REF = "#/components/schemas/"
QUERY_ALIASES = {"socks": "proxy", "socks5": "proxy", "сокс": "proxy", "прокси": "proxy"}
OBJECT_PATH = re.compile(r"/api/(nodes|hosts|config-profiles)(?:/\{uuid\})?")


@lru_cache(maxsize=4)
def _load(version):
    return json.loads((REFERENCE_DIR / f"api-{version}.json").read_text(encoding="utf-8"))


def _installed_version():
    try:
        status, data = core.remnawave_request("GET", "/system/metadata")
    except (OSError, ValueError):
        return None
    if status != 200 or not isinstance(data, dict) or not isinstance(data.get("response"), dict):
        return None
    version = data["response"].get("version")
    return version.removeprefix("v") if isinstance(version, str) else None


def _support(operation):
    method, path = operation["method"], operation["path"]
    if method == "GET" and (OBJECT_PATH.fullmatch(path) or path in ("/api/internal-squads", "/api/internal-squads/{uuid}")):
        return "remnawave_read"
    if method in {"POST", "PATCH"} and path in ("/api/nodes", "/api/hosts", "/api/config-profiles"):
        return "remnawave_change"
    if method == "DELETE" and OBJECT_PATH.fullmatch(path) and path.endswith("/{uuid}"):
        return "remnawave_change"
    if method == "POST" and path in ("/api/nodes/{uuid}/actions/enable", "/api/nodes/{uuid}/actions/disable"):
        return "remnawave_change"
    if method == "POST" and path == "/api/nodes/{uuid}/actions/restart":
        return "remnawave_change (текущая обёртка отправляет {}, сверь обязательные поля версии)"
    if method == "GET" and path == "/api/keygen":
        return "provisioning_write_node_secret (операция установки ноды)"
    if method == "PATCH" and path == "/api/internal-squads":
        return "provisioning_add_squad_inbound (операция установки ноды)"
    return "Документация API"


def _terms(text):
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return re.findall(r"[\w]+", text.casefold().replace("_", " "))


def _refs(value):
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str) and ref.startswith(SCHEMA_REF):
            yield ref.removeprefix(SCHEMA_REF)
        for item in value.values():
            yield from _refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _refs(item)


def _fields(schema, schemas, visited):
    if isinstance(schema, list):
        for value in schema:
            yield from _fields(value, schemas, visited)
    elif isinstance(schema, dict):
        yield from schema.get("properties", {})
        ref = schema.get("$ref", "")
        if isinstance(ref, str) and ref.startswith(SCHEMA_REF):
            name = ref.removeprefix(SCHEMA_REF)
            if name in schemas and name not in visited:
                visited.add(name)
                yield from _fields(schemas[name], schemas, visited)
        for value in schema.values():
            yield from _fields(value, schemas, visited)


@lru_cache(maxsize=4)
def _index(version):
    data = _load(version)
    result = []
    for operation in data["operations"]:
        headline = " ".join(_terms(" ".join(operation[key] for key in ("method", "path", "id", "group"))))
        request_fields = set(_fields(operation.get("request"), data["schemas"], set()))
        response_fields = set(_fields(operation.get("responses"), data["schemas"], set()))
        parameter_names = {parameter["name"] for parameter in operation.get("parameters", []) if "name" in parameter}
        request_text = " ".join(_terms(" ".join(sorted(request_fields | parameter_names))))
        response_text = " ".join(_terms(" ".join(sorted(response_fields))))
        result.append((operation, headline, request_text, response_text))
    return result


def describe(args):
    versions = sorted(
        (file.stem.removeprefix("api-") for file in REFERENCE_DIR.glob("api-*.json")),
        key=lambda version: tuple(int(part) for part in version.split(".")),
    )
    if not versions:
        raise ValueError("Справочник OpenAPI Remnawave не установлен")
    requested = args.get("version")
    if requested is not None and requested not in versions:
        raise ValueError(f"Доступные версии справочника: {', '.join(versions)}")
    installed = _installed_version() if requested is None else None
    version = requested or (installed if installed in versions else versions[-1])
    data = _load(version)
    result = {
        "installed_version": installed,
        "reference_version": version,
        "exact_match": installed == version if installed else None,
        "source": data["source"],
        "documentation": DOCUMENTATION,
    }

    name = str(args.get("schema", "")).strip()
    if name:
        if name not in data["schemas"]:
            raise ValueError("Схема отсутствует в выбранной версии справочника")
        return {**result, "schema": name, "definition": data["schemas"][name]}

    method = str(args.get("method", "")).strip().upper()
    path = str(args.get("path", "")).strip().strip("/")
    if path:
        path = "/" + path
    if path and not path.startswith("/api/"):
        path = "/api" + path
    terms = [QUERY_ALIASES.get(term, term) for term in _terms(str(args.get("query", ""))[:160])]
    matches = []
    for operation, headline, request_text, response_text in _index(version):
        if (method and operation["method"] != method) or (path and operation["path"] != path):
            continue
        if not all(term in headline or term in request_text or term in response_text for term in terms):
            continue
        score = sum(3 if term in headline else 2 if term in request_text else 1 for term in terms)
        matches.append((score, operation))
    matches.sort(key=lambda pair: -pair[0])

    if method and path and len(matches) == 1:
        operation = matches[0][1]
        models = sorted(set(_refs(operation)))
        return {**result, "operation": {**operation, "tool": _support(operation)},
                "models": models}

    offset = max(0, int(args.get("offset", 0)))
    limit = min(40, max(1, int(args.get("limit", 20))))
    items = [
        {**{key: operation[key] for key in ("method", "path", "id", "group")}, "tool": _support(operation)}
        for _, operation in matches[offset:offset + limit]
    ]
    return {
        **result,
        "groups": dict(Counter(op["group"] for _, op in matches)),
        "total": len(matches),
        "operations": items,
        "next_offset": offset + limit if offset + limit < len(matches) else None,
    }
