"""Minimal product facts for supply tests that do not exercise domain selection."""
import json


def write_family_facts(data, name="print farm", keywords=("print farm queue", "filament drying")):
    (data / "family-facts.json").write_text(json.dumps({
        "product": {"name": name, "what": "%s workflow" % name,
                    "keywords": list(keywords)},
        "icp": [{"hypothesis": "operators with queue conflicts"}],
    }, ensure_ascii=False), encoding="utf-8")
