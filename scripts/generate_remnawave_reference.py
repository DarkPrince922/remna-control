#!/usr/bin/env python3
"""Extract structural API facts from a Remnawave release's OpenAPI file."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re


HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
DOC_KEYS = {"description", "title", "example", "examples", "externalDocs", "deprecatedMessage"}
NAMED_DEFINITIONS = {"properties", "patternProperties", "dependentSchemas"}


def shape(schema):
    if isinstance(schema, list):
        return [shape(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    result = {}
    for key, value in schema.items():
        if key in DOC_KEYS:
            continue
        if key in NAMED_DEFINITIONS:
            result[key] = {name: shape(definition) for name, definition in value.items()}
        elif key in {"enum", "const", "default"}:
            result[key] = value
        else:
            result[key] = shape(value)
    return result


def content_schema(response):
    return {
        media_type: shape(contents.get("schema", {}))
        for media_type, contents in response.get("content", {}).items()
    }


def build_reference(openapi, source):
    operations = []
    for path, methods in openapi["paths"].items():
        for method, operation in methods.items():
            if method not in HTTP_METHODS:
                continue
            row = {
                "method": method.upper(),
                "path": path,
                "id": operation["operationId"],
                "group": operation["tags"][0].removesuffix(" Controller"),
            }
            if operation.get("parameters"):
                row["parameters"] = shape(operation["parameters"])
            if operation.get("requestBody"):
                body = operation["requestBody"]
                row["request"] = {"required": body.get("required", False), "content": content_schema(body)}
            if "security" in operation:
                row["security"] = operation["security"]
            if operation.get("deprecated"):
                row["deprecated"] = True
            row["responses"] = {code: content_schema(response) for code, response in operation["responses"].items()}
            operations.append(row)
    return {
        "version": openapi["info"]["version"],
        "source": source,
        "operations": sorted(operations, key=lambda row: (row["group"], row["path"], row["method"])),
        "schemas": {name: shape(definition) for name, definition in openapi["components"]["schemas"].items()},
    }


def render_index(reference):
    groups = defaultdict(list)
    for operation in reference["operations"]:
        groups[operation["group"]].append(operation)
    lines = [
        f'# Remnawave {reference["version"]} API',
        "",
        f'{len(reference["operations"])} операций и {len(reference["schemas"])} схем из официального OpenAPI.',
        "",
        f'Источник: {reference["source"]}',
        "",
        "Типы запросов и ответов доступны через `remnawave_api_reference` и в версионном JSON рядом с этим файлом.",
    ]
    for group, items in groups.items():
        lines += ["", f"## {group}", ""]
        for op in items:
            lines.append(f'- `{op["method"]} {op["path"]}` — `{op["id"]}`')
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("openapi", type=Path)
    parser.add_argument("--source", required=True, help="Provenance of the OpenAPI file")
    parser.add_argument("--out", type=Path, default=Path("skills/remnawave-ops/references"))
    parser.add_argument("--index", action="store_true")
    args = parser.parse_args()
    reference = build_reference(json.loads(args.openapi.read_text(encoding="utf-8")), args.source)
    version = reference["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError(f"Unexpected Remnawave API version: {version}")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"api-{version}.json").write_text(json.dumps(reference, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.index:
        (args.out / f"api-{version}.md").write_text(render_index(reference), encoding="utf-8")


if __name__ == "__main__":
    main()
