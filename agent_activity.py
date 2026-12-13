"""Bounded activity metadata for chat. Tool inputs and results stay out of the trace."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import sqlite3
import time
import uuid

import server as core

CURRENT_TOOL = ContextVar("current_agent_tool", default=None)


TOOL_LABELS = {
    "web_search": "Поиск в интернете",
    "list_servers": "Каталог серверов",
    "check_ssh": "Проверка SSH",
    "ssh_run": "Команда SSH",
    "remnawave_change": "Изменение в Remnawave",
    "remnawave_api_reference": "Справочник API Remnawave",
    "agent_memory_search": "Поиск по истории операций",
    "check_tspu_ip": "Проверка IP в Cheburcheck",
    "inspect_node_route": "Геолокация панели и проверка IP ноды",
    "cloudflare_list_zones": "Зоны Cloudflare",
    "cloudflare_list_dns_records": "Записи DNS в Cloudflare",
    "cloudflare_upsert_a_record": "Запись DNS в Cloudflare",
    "cloudflare_add_cdn_record": "Запись DNS для CDN",
    "cdn_inspect": "Проверка ресурса CDN",
    "cdn_change": "Изменение CDN",
    "provisioning_append_lte_inbound": "Добавление LTE inbound",
    "provisioning_prepare_from_chat": "Подготовка плана ноды",
    "provisioning_write_node_secret": "Настройка доступа ноды",
    "provisioning_add_squad_inbound": "Настройка группы Remnawave",
}
REMNA_LABELS = {
    "nodes": "Ноды Remnawave",
    "hosts": "Хосты Remnawave",
    "config-profiles": "Профили Remnawave",
    "internal-squads": "Группы Remnawave",
}


def decode(value):
    return json.loads(value) if value else {}


def update_work_plan(task_id, steps, explanation=""):
    statuses = {"pending", "inProgress", "completed", "blocked"}
    if not isinstance(steps, list) or not 1 <= len(steps) <= 16:
        raise ValueError("План должен содержать от 1 до 16 шагов")
    plan = []
    for item in steps:
        text = item.get("step") if isinstance(item, dict) else None
        status = item.get("status", "pending") if isinstance(item, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 400 or not isinstance(status, str) or status not in statuses:
            raise ValueError("Каждый шаг требует короткого описания и допустимого статуса")
        plan.append({"step": text.strip(), "status": status})
    record(task_id, work_plan={"steps": plan, "explanation": str(explanation or "")[:800]})
    return {"updated": True}


def record(task_id, phase=None, *, tool=None, summary=None, approval_id=None, executing=False, message=None,
           status_command=None, work_plan=None, plan_proposal=None):
    if not task_id:
        return
    try:
        with core.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT status,activity_json FROM agent_tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                return
            data = decode(row["activity_json"])
            now = int(time.time() * 1000)
            events = data.setdefault("events", [])
            phase_changed = phase and (not events or events[-1]["kind"] != phase)
            if phase_changed:
                events.append({"kind": phase, "at": now})
            if not any((phase_changed, tool, approval_id, message, status_command, work_plan, plan_proposal)) and (summary is None or summary == data.get("summary")):
                return
            if work_plan or plan_proposal:
                if row["status"] not in {"running", "waiting_approval"}:
                    return
                if work_plan:
                    data["work_plan"] = work_plan
                if plan_proposal:
                    data["plan_proposal"] = plan_proposal[:18000]
            if status_command:
                events.append({"kind": "ssh_status_command", "id": CURRENT_TOOL.get(), "command": status_command, "at": now})
            if approval_id:
                events.append({"kind": "execute" if executing else "approval", "id": approval_id,
                               "tool_id": CURRENT_TOOL.get(), "at": now})
            if tool:
                events.append({**tool, "at": now})
                tools = data.setdefault("tools", {})
                if tool["kind"] == "tool_started":
                    tools[tool["id"]] = tool["label"]
                else:
                    tools.pop(tool["id"], None)
            if summary is not None:
                data["summary"] = summary[:6000]
                step = next((event for event in reversed(events) if event["kind"] == "reasoning"), None)
                if step:
                    step["summary"] = data["summary"][:2400]
            if message:
                if row["status"] in {"stopping", "stopped"}:
                    return
                message_id, text, complete = message
                part = next((event for event in reversed(events) if event["kind"] == "message" and event["id"] == message_id), None)
                if part is None:
                    part = {"kind": "message", "id": message_id, "at": now, "text": ""}
                    events.append(part)
                part["text"] = text if complete else part["text"] + text
                remaining = 120000
                for event in reversed(events):
                    if event["kind"] == "message":
                        event["text"] = event["text"][-remaining:] if remaining else ""
                        remaining -= len(event["text"])
            data["events"] = events[-256:]
            data["last_event_at"] = now
            encoded = json.dumps(data, ensure_ascii=False)
            if message:
                output = "\n\n".join(event["text"] for event in data["events"] if event["kind"] == "message" and event["text"])
                conn.execute("UPDATE agent_tasks SET activity_json=?,output=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                             (encoded, output[-120000:], task_id))
            else:
                conn.execute("UPDATE agent_tasks SET activity_json=? WHERE id=?", (encoded, task_id))
    except sqlite3.Error:
        # A trace write must never change the outcome of an infrastructure call.
        return


@contextmanager
def track_tool(task_id, name, args):
    if not task_id:
        yield
        return
    label = TOOL_LABELS.get(name, "Инструмент MCP")
    if name == "remnawave_read" and isinstance(args, dict):
        resource = args.get("resource")
        label = REMNA_LABELS.get(resource, "Чтение Remnawave") if isinstance(resource, str) else "Чтение Remnawave"
    call = {"id": uuid.uuid4().hex[:16], "label": label}
    record(task_id, tool={**call, "kind": "tool_started"})
    outcome = "tool_failed"
    result = {}
    context = CURRENT_TOOL.set(call["id"])
    try:
        yield result
        outcome = "tool_finished" if result.get("exit_code", 0) == 0 else "tool_failed"
    finally:
        CURRENT_TOOL.reset(context)
        record(task_id, tool={**call, **result, "kind": outcome})


def append_message(task_id, text):
    record(task_id, message=(uuid.uuid4().hex, text, True))
