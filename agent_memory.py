"""Recall successful infrastructure operations across agent chats."""

import json
import re
import sqlite3
import time

import agent_activity
import server as core


def record(approval_id, result):
    encrypted = core.cipher().encrypt(json.dumps(result, ensure_ascii=False).encode()).decode()
    sql = "UPDATE agent_approvals SET result_enc=?,updated_at=CURRENT_TIMESTAMP WHERE id=?"
    try:
        with core.db() as conn:
            conn.execute(sql, (encrypted, approval_id))
    except sqlite3.Error:
        # An infrastructure action may already have succeeded. Preserve its result.
        return


def _legacy_success(row):
    events = agent_activity.decode(row["activity_json"]).get("events", [])
    for event in events:
        if event["kind"] == "execute" and event.get("id") == row["id"] and event.get("tool_id"):
            for result in events:
                if result["kind"] == "tool_finished" and result.get("id") == event["tool_id"]:
                    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(result["at"] / 1000))
    return None


def _endpoint(value):
    if isinstance(value, str) and len(value) <= 253 and re.fullmatch(r"[a-zA-Z0-9.:[\]_-]+", value):
        return value
    return None


def _object_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9-]{1,64}", value) else None


def _label(value):
    if not isinstance(value, str):
        return None
    return re.sub(r"(://)[^\s/@]+@", r"\1", value)[:500]


def _details(action, payload, evidence):
    if action == "ssh_run":
        return {"server_id": payload["server_id"], "job_id": evidence.get("job_id"), "exit_code": 0}
    if action == "cloudflare_upsert_a_record":
        return {key: payload[key] for key in ("operation", "name", "ipv4", "ttl")}
    if action == "provisioning_write_node_secret":
        return {"server_id": payload["server_id"], "file": "/opt/remnanode/.env"}
    if action == "provisioning_add_squad_inbound":
        return {"uuid": _object_id(payload.get("uuid")), "http_status": evidence.get("http_status")}
    if action == "cloudflare_add_cdn_record":
        return {key: payload[key] for key in ("type", "name", "ttl")}
    if action == "cdn_change":
        return {"provider": payload["provider"], "operation": payload["operation"], "domain": payload["domain"],
                "origin": payload.get("origin"), "operation_id": evidence.get("operation_id"),
                "id": evidence.get("id") or evidence.get("result_id"), "status": evidence.get("status"),
                "done": evidence.get("done")}
    if action == "provisioning_append_lte_inbound":
        return {"uuid": _object_id(payload.get("node_uuid")), "profile_uuid": _object_id(payload.get("profile_uuid")),
                "port": payload["inbound"]["port"], "http_status": evidence.get("http_status")}
    body = payload.get("payload")
    if not isinstance(body, dict):
        body = {}
    resource = payload["path"].split("/")[1]
    details = {
        "method": payload["method"], "path": payload["path"],
        "uuid": _object_id(evidence.get("uuid") or body.get("uuid")),
        "name": _label(evidence.get("name") or evidence.get("remark") or body.get("name") or body.get("remark")),
        "http_status": evidence.get("http_status"),
    }
    if resource in {"nodes", "hosts"}:
        details["address"] = _endpoint(body.get("address"))
        if type(body.get("port")) is int:
            details["port"] = body["port"]
    if resource == "nodes" and "proxyUrl" in body:
        details["proxy_configured"] = bool(body["proxyUrl"])
    return {key: value for key, value in details.items() if value is not None}


def search(args):
    limit = min(20, max(1, int(args.get("limit", 10))))
    terms = re.findall(r"[\w.-]+", str(args.get("query", ""))[:200].casefold())
    entries = []
    with core.db() as conn:
        rows = conn.execute("""SELECT a.id,a.action,a.summary,a.payload_enc,a.result_enc,a.updated_at,
                                      t.chat_id,t.id AS task_id,t.activity_json,c.title
                               FROM agent_approvals a JOIN agent_tasks t ON t.id=a.task_id
                               LEFT JOIN agent_chats c ON c.id=t.chat_id
                               WHERE a.status IN ('approved','auto_approved')
                                 AND a.action IN ('ssh_run','cloudflare_upsert_a_record','remnawave_change',
                                                  'provisioning_write_node_secret','provisioning_add_squad_inbound',
                                                  'cdn_change','cloudflare_add_cdn_record','provisioning_append_lte_inbound')
                               ORDER BY a.id DESC""")
        for row in rows:
            completed_at = row["updated_at"] if row["result_enc"] else _legacy_success(row)
            if completed_at is None:
                continue
            cipher = core.cipher()
            payload = json.loads(cipher.decrypt(row["payload_enc"].encode()))
            evidence = json.loads(cipher.decrypt(row["result_enc"].encode())) if row["result_enc"] else {}
            if evidence.get("changed") is False:
                continue
            entry = {
                "chat_id": row["chat_id"], "task_id": row["task_id"], "completed_at_utc": completed_at,
                "action": row["action"], "label": _label(row["summary"]),
                "details": _details(row["action"], payload, evidence),
            }
            searchable = (json.dumps(entry, ensure_ascii=False) + " " + (row["title"] or "")).casefold()
            if all(term in searchable for term in terms):
                entries.append(entry)
                if len(entries) == limit:
                    break
    return {"operations": entries}
