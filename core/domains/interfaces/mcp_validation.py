"""MCP input-schema validation before domain dispatch (no external dependencies)."""
from __future__ import annotations


class McpInvalidParams(ValueError):
    def __init__(self, message, field="arguments", missing=None, allowed=None):
        super().__init__(message)
        self.field = field
        self.missing = list(missing or [])
        self.allowed = allowed

    def data(self):
        out = {"field": self.field}
        if self.missing:
            out["missing"] = self.missing
        if self.allowed is not None:
            out["allowed"] = self.allowed
        return out


_TYPE_MAP = {"string": str, "object": dict, "array": list, "boolean": bool, "integer": int, "number": (int, float)}


def _matches(schema, value):
    try:
        _validate_schema(schema, value, "arguments")
        return True
    except McpInvalidParams:
        return False


def _validate_schema(schema, value, path):
    if not isinstance(schema, dict):
        return
    if "if" in schema:
        branch = schema.get("then") if _matches(schema["if"], value) else schema.get("else")
        if isinstance(branch, dict):
            _validate_schema(branch, value, path)
    for sub in schema.get("allOf") or []:
        _validate_schema(sub, value, path)
    expected_type = schema.get("type")
    if expected_type and value is not None:
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        ok = False
        for t in types:
            py = _TYPE_MAP.get(t)
            if py is None or (isinstance(value, py) and not (t in ("integer", "number") and isinstance(value, bool))):
                ok = True
        if not ok:
            raise McpInvalidParams("%s must be %s" % (path, expected_type), path)
    if schema.get("enum") and value not in schema["enum"]:
        raise McpInvalidParams("%s is not in allowed values" % path, path, allowed=schema["enum"])
    if not isinstance(value, dict):
        return
    missing = [k for k in schema.get("required") or [] if value.get(k) is None or (isinstance(value.get(k), str) and not value.get(k).strip())]
    if missing:
        raise McpInvalidParams("missing required parameter(s): " + ", ".join(missing), path + "." + missing[0], ["arguments." + k for k in missing])
    props = schema.get("properties") or {}
    for key, spec in props.items():
        if key in value and value[key] is not None:
            _validate_schema(spec, value[key], path + "." + key)


def validate_tool_arguments(name, arguments, tools):
    tool = next((t for t in tools if t.get("name") == name), None)
    if tool is None:
        raise McpInvalidParams("unknown tool %r" % name, "params.name", allowed=[t.get("name") for t in tools])
    if not isinstance(arguments, dict):
        raise McpInvalidParams("arguments must be a JSON object", "arguments")
    _validate_schema(tool.get("inputSchema") or {}, arguments, "arguments")
