"""Content CLI commands: rules, brief, review, audit and cadence plan."""
from __future__ import annotations

import json
from pathlib import Path


def _content_facts(path):
    """Load product facts for content positioning; None when not supplied."""
    if not str(path or "").strip():
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit("--facts 需要 JSON 对象（product/icp/value_events）")
    return data


def cmd_content(args):
    from core import content_ops
    if args.action == "rules":
        print(content_ops.render_rules(args.channel))
        return 0
    if args.action == "brief":
        b = content_ops.brief(
            args.channel, args.topic, audience=args.audience or "",
            product=args.product or "", evidence=args.evidence or "",
            cta=args.cta, title=args.title or "",
            facts=_content_facts(getattr(args, "facts", "")))
        if args.json:
            print(json.dumps(b, ensure_ascii=False, indent=1))
        else:
            print(content_ops.render_brief(b))
        return 0
    if args.action == "review":
        from core import editorial_review
        text = Path(args.file).read_text(encoding="utf-8") if args.file else (args.text or "")
        result = (editorial_review.validate(args.channel, text,
                    json.loads(Path(args.record).read_text(encoding="utf-8")))
                  if args.record else editorial_review.packet(args.channel, text, args.title))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok", True) else 2
    if args.action == "audit":
        if args.file:
            text = Path(args.file).read_text(encoding="utf-8")
        else:
            text = args.text or ""
        titles = None
        if args.titles:
            titles = json.loads(Path(args.titles).read_text(encoding="utf-8"))
        if args.file and "## D2-" in text:
            res = content_ops.audit_file(args.channel, text, strict=args.strict, titles=titles)
        else:
            res = content_ops.audit_text(args.channel, text, title=args.title or "",
                                         strict=args.strict)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            print(content_ops.render_audit(res))
        return 0 if res["ok"] else 2
    if args.action == "plan":
        channels = [x.strip() for x in (args.channels or "").split(",") if x.strip()]
        raw_weekdays = (getattr(args, "weekdays", "") or "").strip()
        weekdays = None
        if raw_weekdays:
            names = [x.strip() for x in raw_weekdays.split(",") if x.strip()]
            weekdays = {c: names for c in content_ops.CHANNELS}
        p = content_ops.plan(start=args.start or None, days=args.days,
                             channels=channels,
                             cadence=getattr(args, "cadence", "evidence"),
                             facts=_content_facts(getattr(args, "facts", "")),
                             weekdays=weekdays)
        if args.json:
            text = json.dumps(p, ensure_ascii=False, indent=1)
        else:
            text = content_ops.render_plan(p)
        if args.out:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
            print(f"已写入 {args.out}")
            if not args.json:
                return 0
        print(text)
        return 0
    return 0
