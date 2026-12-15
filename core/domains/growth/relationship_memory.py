"""Persistent cross-store Relationship Memory for Growovo (GRW-01)."""
from __future__ import annotations

import copy, datetime as dt, hashlib, json, os, re, threading
from contextlib import contextmanager
from email.utils import parseaddr
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore

_STORE_LOCKS_GUARD = threading.Lock()
_STORE_LOCKS: Dict[str, threading.RLock] = {}

QUESTION_STATES = ("open", "message_sent", "answered", "resolved")
RESOLUTION_STATES = ("message_sent", "answered", "resolved")

from core import conversion, followups, gates, growth_engagement, growth_lifecycle, growth_runtime
from core.contacts import Contacts
from core.storage import AppendOnlyJSONL, atomic_write_text

SCHEMA, EVENT_SCHEMA = "growovo.relationship-memory/1", "growovo.relationship-event/1"
TASK_SCHEMA, ASKOVO_FEEDBACK_SCHEMA = "growovo.relationship-task/1", "growovo.askovo-feedback/1"
DIRECTIONS, SENTIMENTS = ("inbound", "outbound", "system"), ("positive", "neutral", "negative")
FEEDBACK_EXPORT_TAGS = ("objection", "feature_request", "pain", "bug", "usability")
POSITIVE_ADVOCACY_TAGS = ("praise", "testimonial", "case_study", "advocate")
ACTIVATION_TAGS = ("activated", "first_success", "onboarding_complete")
OPT_OUT_TAGS = ("dnc", "unsubscribe", "opt_out", "do_not_contact")
PLATFORM_ALIASES = {
    "gmail": "email", "mail": "email", "smtp": "email", "github_app": "github", "gh": "github",
    "twitter": "x", "x_dm": "x", "hackernews": "hn", "hacker_news": "hn",
}
PLATFORM_PRIORITY = ("email", "github", "x", "linkedin", "reddit", "discord", "hn", "contact_id")
STAGE_RANK = {
    "unknown": 0, "prospect": 1, "contacted": 2, "silent": 2, "engaged": 3,
    "trial": 4, "active": 5, "churn_risk": 5, "churned": 5, "customer": 6, "do_not_contact": 99,
}
FOLLOWUP_STAGE_MAP = {"contacted": "contacted", "replied": "engaged", "asked": "engaged", "used": "active"}
LIFECYCLE_STAGE_MAP = {"payment": "customer", "activation": "active", "retention": "active", "trial": "trial", "engagement": "engaged"}
DEAL_STAGE_MAP = {
    "contacted": "contacted", "engaged": "engaged", "qualified": "engaged", "sample_offered": "engaged",
    "sample_received": "trial", "sample_delivered": "trial", "readback": "trial", "quoted": "trial",
    "sow_sent": "trial", "paid": "customer", "delivered": "customer", "repeat": "customer",
}


def _now(value: Optional[str] = None) -> dt.datetime:
    if not value:
        return dt.datetime.now().astimezone()
    text = str(value).strip()
    stamp = dt.datetime.fromisoformat((text + "T00:00:00+00:00") if len(text) == 10 else text.replace("Z", "+00:00"))
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=dt.timezone.utc)


def _iso(moment: Optional[dt.datetime] = None) -> str:
    return (moment or _now()).isoformat(timespec="seconds")


def _norm_platform(platform: str) -> str:
    raw = re.sub(r"[^a-z0-9_]+", "_", str(platform or "").strip().lower()).strip("_")
    return PLATFORM_ALIASES.get(raw, raw or "unknown")


def _norm_identity(platform: str, value: str) -> Optional[Tuple[str, str, str]]:
    plat, raw = _norm_platform(platform), str(value or "").strip()
    if not raw:
        return None
    if plat == "email":
        val = (parseaddr(raw)[1] or raw).strip().lower()
        return (f"email:{val}", "email", val) if "@" in val else None
    if plat == "x":
        h = raw.split("/")[-1].lstrip("@").strip().lower()
        return (f"x:@{h}", "x", f"@{h}") if h else None
    if plat == "github":
        h = re.sub(r"^https?://(www\.)?github\.com/", "", raw, flags=re.I).strip("/").split("/")[0].lstrip("@").strip().lower()
        return (f"github:{h}", "github", h) if h else None
    return (f"contact_id:{raw}", "contact_id", raw) if plat == "contact_id" else (f"{plat}:{raw.lower()}", plat, raw.lower())


def _identities_from_token(token: str, default_platform: str = "") -> List[Tuple[str, str, str]]:
    raw = str(token or "").strip()
    if not raw:
        return []
    cands = [
        _norm_identity(*raw.split(":", 1)) if (":" in raw and not raw.startswith("http")) else None,
        _norm_identity(default_platform, raw) if default_platform else None,
        _norm_identity("email", raw) if ("@" in raw and "." in raw.split("@")[-1] and not raw.startswith("@")) else None,
    ]
    out = list(dict.fromkeys(i for i in cands if i))
    return out or ([fb] if (fb := _norm_identity("contact_id", raw)) else [])


def _suppression_tokens(suppressions: Iterable[str]) -> Set[str]:
    tokens: Set[str] = set()
    for raw in suppressions:
        if not (val := str(raw or "").strip()):
            continue
        low = val.lower()
        tokens.update({val, low})
        if low.startswith("@"):
            tokens.update({low[1:], f"x:{low}"})
        elif "@" in low and "." in low.split("@")[-1]:
            tokens.add(f"email:{low}")
        if ":" in low and (norm := _norm_identity(*low.split(":", 1))):
            tokens.update({norm[0], norm[2], norm[2].lstrip("@")})
    return tokens


def _entity_matches_suppression(entity: Dict[str, Any], sup_tokens: Set[str]) -> bool:
    if not sup_tokens:
        return False
    cands = {str(entity.get("entity_id") or "").lower(), str(entity.get("canonical_identity") or "").lower()}
    for alias in entity.get("aliases") or []:
        low = str(alias).strip().lower()
        cands.update({low, low.split(":", 1)[1], low.split(":", 1)[1].lstrip("@")} if ":" in low else {low})
    for plat, val in (entity.get("platforms") or {}).items():
        low = str(val).strip().lower()
        cands.update({low, low.lstrip("@"), f"{plat}:{low}", "@" + low.lstrip("@") if plat == "x" else low})
    cands.discard("")
    return bool(cands & sup_tokens)


def _primary_identity(identities: List[Tuple[str, str, str]]) -> str:
    rank = {p: i for i, p in enumerate(PLATFORM_PRIORITY)}
    return sorted(identities, key=lambda item: (rank.get(item[1], 50), item[0]))[0][0]


def _is_question_text(text: str, tags: Iterable[str]) -> bool:
    return bool({str(t).lower() for t in tags} & {"question", "support", "bug", "issue", "help"}) or any(
        tok in str(text or "").lower() for tok in ("?", "？", "how do i", "how to", "can you", "help", "doesn't work", "failed", "error"))


def _merge_unique(target: List[str], values: Iterable[str]) -> List[str]:
    return sorted({str(v).strip() for v in list(target) + list(values) if str(v or "").strip()})


def _new_entity(entity_id: str, canonical: str, now_iso: str) -> Dict[str, Any]:
    return {
        "entity_id": entity_id, "canonical_identity": canonical, "name": "", "org": "", "title": "",
        "platforms": {}, "aliases": [], "sources": [], "service_ids": [], "suppressed": False,
        "suppression_reasons": [], "relationship_stage": "prospect", "lifecycle_stage": "unknown",
        "lifecycle_health": "unknown", "deal_stage": "", "deal_ids": [], "followup_ids": [],
        "conversation_ids": [], "last_touch": {}, "open_questions": [], "due_followups": [],
        "feedback_signals": [], "interaction_count": 0, "updated_at": now_iso,
    }


def _make_task(task_id: str, ent: Dict[str, Any], task_type: str, priority: int, urgency: str,
               platform: str, target: str, reason: str, action: str, refs: List[str], due_at: str) -> Dict[str, Any]:
    return {
        "schema": TASK_SCHEMA, "task_id": task_id, "entity_id": ent["entity_id"],
        "entity_name": ent.get("name") or ent.get("canonical_identity") or ent["entity_id"],
        "task_type": task_type, "priority": priority, "urgency": urgency, "platform": platform,
        "target": target, "reason": reason, "recommended_action": action, "evidence_refs": refs, "due_at": due_at,
    }


class RelationshipMemoryStore:
    """Unified, persistent Relationship Memory across Growovo's domain stores."""

    def __init__(self, data_dir: Any):
        self.data_dir = Path(data_dir)
        self.memory_path = self.data_dir / "state" / "relationship-memory.json"
        self.events_path = self.data_dir / "state" / "relationship-events.jsonl"
        self.lock_path = self.data_dir / "state" / "relationship-memory.lock"
        self.events_log = AppendOnlyJSONL(self.events_path)

    @contextmanager
    def _transaction(self):
        """Serialize load -> mutate -> append -> save across threads and processes (FIX-08)."""
        key = str(self.memory_path.resolve())
        with _STORE_LOCKS_GUARD:
            tlock = _STORE_LOCKS.setdefault(key, threading.RLock())
        with tlock:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR, 0o644)
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                if fcntl is not None:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                os.close(fd)

    def _seen_event_ids(self, state: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        seen = state.setdefault("seen_event_ids", {})
        if not isinstance(seen, dict):
            seen = {}
            state["seen_event_ids"] = seen
        if not seen and self.events_path.is_file():
            for line in self.events_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                eid = str(ev.get("event_id") or "").strip()
                if eid:
                    seen[eid] = ev
        return seen

    def load(self) -> Dict[str, Any]:
        if not self.memory_path.is_file():
            return {
                "schema": SCHEMA, "updated_at": "", "last_sync_at": "",
                "synced_services": [], "entities": {}, "identity_index": {},
                "seen_event_ids": {},
            }
        payload = json.loads(self.memory_path.read_text(encoding="utf-8"))
        if payload.get("schema") != SCHEMA:
            raise ValueError(f"Relationship Memory schema 不匹配: {payload.get('schema')}")
        payload.setdefault("seen_event_ids", {})
        return payload

    def _save(self, state: Dict[str, Any]) -> None:
        state["schema"] = SCHEMA
        atomic_write_text(self.memory_path, json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n")

    def _discover_services(self, service_id: Optional[str]) -> List[str]:
        if service_id:
            return [str(service_id)]
        found: Set[str] = set()
        if (self.data_dir / "state" / "growth-runtime.sqlite").is_file():
            found.update(str(r.get("id") or "").strip() for r in growth_runtime.list_services(self.data_dir))
        if (eng_dir := self.data_dir / "state" / "growth-engagement").is_dir():
            found.update(p.stem for p in eng_dir.glob("*.json"))
        found.discard("")
        return sorted(found)

    def _touch_entity(self, state: Dict[str, Any], ids: List[Tuple[str, str, str]], source: str,
                      now_iso: str, stats: Dict[str, int]) -> Dict[str, Any]:
        index, entities = state["identity_index"], state["entities"]
        matched = sorted({index[k] for k, _, _ in ids if k in index and index[k] in entities})
        if not matched:
            primary = _primary_identity(ids)
            eid = f"ent-{hashlib.sha256(primary.encode('utf-8')).hexdigest()[:12]}"
            while eid in entities and not (set(entities[eid].get("aliases") or []) & {k for k, _, _ in ids}):
                eid += "-2"
            ent = entities[eid] = _new_entity(eid, primary, now_iso)
            stats["added"] += 1
        else:
            primary_id, ent = matched[0], entities[matched[0]]
            stats["updated"] += 1
            for other_id in matched[1:]:
                self._fold_entity(ent, entities.pop(other_id))
                for k, v in list(index.items()):
                    if v == other_id:
                        index[k] = primary_id
                stats["merged"] += 1
        for key, plat, val in ids:
            index[key] = ent["entity_id"]
            if plat != "contact_id" and plat not in ent["platforms"]:
                ent["platforms"][plat] = val
        ent["aliases"] = _merge_unique(ent["aliases"], [k for k, _, _ in ids])
        ent["sources"] = _merge_unique(ent["sources"], [source])
        if all_tuples := [t for a in ent["aliases"] for t in _identities_from_token(a)]:
            ent["canonical_identity"] = _primary_identity(all_tuples)
        ent["updated_at"] = now_iso
        return ent

    @staticmethod
    def _fold_entity(target: Dict[str, Any], other: Dict[str, Any]) -> None:
        for f in ("name", "org", "title", "deal_stage"):
            target[f] = target.get(f) or other.get(f) or ""
        for plat, val in (other.get("platforms") or {}).items():
            target["platforms"].setdefault(plat, val)
        for lf in ("aliases", "sources", "service_ids", "suppression_reasons", "deal_ids", "followup_ids", "conversation_ids"):
            target[lf] = _merge_unique(target.get(lf) or [], other.get(lf) or [])
        target["suppressed"] = bool(target.get("suppressed") or other.get("suppressed"))
        if STAGE_RANK.get(other.get("relationship_stage", "unknown"), 0) > STAGE_RANK.get(target.get("relationship_stage", "unknown"), 0):
            target["relationship_stage"] = other["relationship_stage"]
        if other.get("last_touch", {}).get("at", "") > target.get("last_touch", {}).get("at", ""):
            target["last_touch"] = copy.deepcopy(other["last_touch"])
        for list_key in ("open_questions", "feedback_signals"):
            seen = {row.get("id") for row in target[list_key]}
            target[list_key].extend(r for r in other.get(list_key) or [] if r.get("id") not in seen)
        target["interaction_count"] = int(target.get("interaction_count") or 0) + int(other.get("interaction_count") or 0)

    def _update_stage(self, entity: Dict[str, Any], candidate: str) -> None:
        if entity.get("suppressed"):
            entity["relationship_stage"] = "do_not_contact"
        elif candidate in ("churn_risk", "churned", "customer", "do_not_contact") or STAGE_RANK.get(candidate, 0) >= STAGE_RANK.get(entity.get("relationship_stage") or "unknown", 0):
            entity["relationship_stage"] = candidate

    def sync_from_stores(self, service_id: Optional[str] = None, *, now: Optional[str] = None) -> Dict[str, Any]:
        with self._transaction():
            return self._sync_from_stores_locked(service_id=service_id, now=now)

    def _sync_from_stores_locked(self, service_id: Optional[str] = None, *, now: Optional[str] = None) -> Dict[str, Any]:
        now_iso, state = _iso(_now(now)), self.load()
        sup_tokens = _suppression_tokens(gates.load_suppressions(self.data_dir))
        services = self._discover_services(service_id)
        scanned = {"contacts": 0, "followups": 0, "deals": 0, "conversations": 0, "lifecycle": 0}
        stats = {"added": 0, "updated": 0, "merged": 0}
        for ent in state["entities"].values():
            ent["due_followups"] = []

        for rec in Contacts(self.data_dir / "contacts.jsonl").all():
            scanned["contacts"] += 1
            ids = (_identities_from_token(f"contact_id:{rec['id']}") if rec.get("id") else []) + [
                n for p, v in (rec.get("platforms") or {}).items() if (n := _norm_identity(p, v))]
            if not ids:
                continue
            ent = self._touch_entity(state, ids, "contacts", now_iso, stats)
            for f in ("name", "org", "title"):
                if rec.get(f):
                    ent[f] = str(rec[f])
            st = rec.get("state") or {}
            for flag in ("dnc", "bounced"):
                if st.get(flag):
                    ent["suppressed"], ent["suppression_reasons"] = True, _merge_unique(ent["suppression_reasons"], [flag])
            if int(st.get("replies") or 0) > 0:
                self._update_stage(ent, "engaged")

        for rec in followups.Followups(self.data_dir / "followups.jsonl").all():
            scanned["followups"] += 1
            if not (ids := _identities_from_token(rec.get("target") or "", rec.get("platform") or "")):
                continue
            ent = self._touch_entity(state, ids, "followups", now_iso, stats)
            ent["followup_ids"] = _merge_unique(ent["followup_ids"], [rec.get("id") or ""])
            stage = str(rec.get("stage") or "")
            if stage in FOLLOWUP_STAGE_MAP:
                self._update_stage(ent, FOLLOWUP_STAGE_MAP[stage])
            touches = rec.get("touches") or []
            if touches and str(touches[-1].get("at") or "") >= str(ent.get("last_touch", {}).get("at") or ""):
                last = touches[-1]
                ent["last_touch"] = {"at": str(last.get("at") or ""), "platform": _norm_platform(last.get("channel") or rec.get("platform") or ""),
                                     "direction": "inbound" if last.get("result") in followups.SUBSTANTIVE else "outbound",
                                     "summary": str(last.get("note") or f"followup:{last.get('result', '')}")}
            if rec.get("status") == "open" and rec.get("next_due"):
                ent["due_followups"].append({"id": rec["id"], "source": "followup", "platform": _norm_platform(rec.get("platform") or ""),
                                             "stage": stage, "next_due": str(rec["next_due"]),
                                             "note": str((touches[-1].get("note") if touches else "") or rec.get("source") or "")})

        for deal in conversion.Deals(self.data_dir / "deals.jsonl").all():
            scanned["deals"] += 1
            if not (ids := _identities_from_token(str(deal.get("contact_id") or ""))):
                continue
            ent = self._touch_entity(state, ids, "deals", now_iso, stats)
            ent["deal_ids"] = _merge_unique(ent["deal_ids"], [deal.get("id") or ""])
            ent["name"] = ent.get("name") or str(deal.get("name") or "")
            ent["deal_stage"] = d_stage = str(deal.get("stage") or "")
            if d_stage in DEAL_STAGE_MAP:
                self._update_stage(ent, DEAL_STAGE_MAP[d_stage])
            if d_stage not in ("lost", "repeat") and deal.get("next_due"):
                ent["due_followups"].append({"id": deal["id"], "source": "deal", "platform": next(iter(ent["platforms"]), "email"),
                                             "stage": d_stage, "next_due": str(deal["next_due"]), "note": f"deal stage {d_stage}"})

        for sid in services:
            for conv in growth_engagement.list_conversations(self.data_dir, sid):
                scanned["conversations"] += 1
                src = str(conv.get("source") or "unknown")
                if not (ids := _identities_from_token(str(conv.get("actor_id") or conv.get("author") or ""), src)):
                    continue
                ent = self._touch_entity(state, ids, "engagement", now_iso, stats)
                ent["service_ids"] = _merge_unique(ent["service_ids"], [sid])
                ent["conversation_ids"] = _merge_unique(ent["conversation_ids"], [conv["id"]])
                self._update_stage(ent, "active" if conv.get("existing_user") else "engaged")
                rec_at, body, ref = str(conv.get("received_at") or ""), str(conv.get("body") or "")[:240], str(conv.get("url") or conv["id"])
                if rec_at >= str(ent.get("last_touch", {}).get("at") or ""):
                    ent["last_touch"] = {"at": rec_at, "platform": _norm_platform(src), "direction": "inbound", "summary": body, "external_ref": ref}
                qid = f"conv:{conv['id']}"
                if conv.get("status") in growth_engagement.OPEN:
                    if not any(q.get("id") == qid for q in ent["open_questions"]):
                        ent["open_questions"].append({"id": qid, "platform": _norm_platform(src), "summary": body, "opened_at": rec_at, "external_ref": ref, "status": "open"})
                else:
                    for q in ent["open_questions"]:
                        if q.get("id") == qid:
                            q["status"] = "answered"

            for row in growth_lifecycle.project(self.data_dir, sid, now=now_iso).get("contacts") or []:
                scanned["lifecycle"] += 1
                if not (ids := [t for a in (row.get("aliases") or [row.get("subject_id")]) for t in _identities_from_token(a)]):
                    continue
                ent = self._touch_entity(state, ids, "lifecycle", now_iso, stats)
                ent["service_ids"] = _merge_unique(ent["service_ids"], [sid])
                ent["lifecycle_stage"] = str(row.get("stage") or "unknown")
                ent["lifecycle_health"] = health = str(row.get("current_relationship_state") or "unknown")
                if health == "do_not_contact":
                    ent["suppressed"], ent["suppression_reasons"] = True, _merge_unique(ent["suppression_reasons"], ["lifecycle_dnc"])
                elif health in ("churn_risk", "churned"):
                    self._update_stage(ent, health)
                elif ent["lifecycle_stage"] in LIFECYCLE_STAGE_MAP:
                    self._update_stage(ent, LIFECYCLE_STAGE_MAP[ent["lifecycle_stage"]])

        suppressed_count = 0
        for ent in state["entities"].values():
            if _entity_matches_suppression(ent, sup_tokens):
                ent["suppressed"], ent["suppression_reasons"] = True, _merge_unique(ent["suppression_reasons"], ["suppress_list"])
            if ent.get("suppressed"):
                ent["relationship_stage"] = "do_not_contact"
                suppressed_count += 1
        state.update({"updated_at": now_iso, "last_sync_at": now_iso, "synced_services": services})
        self._save(state)
        return {"schema": SCHEMA, "synced_at": now_iso, "services_synced": services, "entities_total": len(state["entities"]),
                "entities_added": stats["added"], "entities_updated": stats["updated"], "merged_identities": stats["merged"],
                "suppressed_entities": suppressed_count, "sources_scanned": scanned}

    @staticmethod
    def _question_matches_outbound(
        question: Dict[str, Any],
        *,
        reply_to_id: str,
        question_id: str,
        issue_id: str,
        conversation_id: str,
        external_ref: str,
    ) -> bool:
        """Match an outbound reply to a specific open question (never blanket-close by platform)."""
        qid = str(question.get("id") or "").strip()
        q_int = str(question.get("interaction_id") or "").strip()
        q_bare = qid[4:] if qid.startswith("evt:") else qid
        if reply_to_id and reply_to_id in {qid, q_int, q_bare}:
            return True
        if question_id and question_id in {qid, q_bare}:
            return True
        if issue_id and str(question.get("issue_id") or "").strip() == issue_id:
            return True
        if conversation_id and str(question.get("conversation_id") or "").strip() == conversation_id:
            return True
        if external_ref and str(question.get("external_ref") or "").strip() == external_ref:
            return True
        return False

    def record_interaction(
        self, entity_id: str, *, platform: str, direction: str, summary: str, sentiment: str = "neutral",
        feedback_tags: Optional[Iterable[str]] = None, external_ref: Optional[str] = None,
        occurred_at: Optional[str] = None, service_id: Optional[str] = None,
        interaction_id: Optional[str] = None, conversation_id: Optional[str] = None,
        reply_to_id: Optional[str] = None, issue_id: Optional[str] = None,
        question_id: Optional[str] = None, resolution_state: Optional[str] = None,
    ) -> Dict[str, Any]:
        raw_id, norm_plat, clean = str(entity_id or "").strip(), _norm_platform(platform), str(summary or "").strip()
        if not raw_id or norm_plat == "unknown" or not clean or direction not in DIRECTIONS or sentiment not in SENTIMENTS:
            raise ValueError("entity_id/platform/summary 必填且 direction/sentiment 必须合法")
        res_state = str(resolution_state or ("answered" if direction == "outbound" else "")).strip().lower()
        if res_state and res_state not in RESOLUTION_STATES:
            raise ValueError(f"resolution_state 必须属于 {RESOLUTION_STATES}，收到 {resolution_state!r}")
        tags = sorted({str(t).strip().lower() for t in (feedback_tags or []) if str(t or "").strip()})
        ext_ref = str(external_ref or "").strip()
        conv_id = str(conversation_id or "").strip()
        rep_to = str(reply_to_id or "").strip()
        iss_id = str(issue_id or "").strip()
        q_target = str(question_id or "").strip()
        ts, now_iso = (_iso(_now(occurred_at)) if occurred_at else _iso()), _iso()

        with self._transaction():
            state = self.load()
            entities, index = state["entities"], state["identity_index"]
            seen_events = self._seen_event_ids(state)

            resolved = raw_id if raw_id in entities else index.get(raw_id) or next(
                (index[k] for k, _, _ in _identities_from_token(raw_id, norm_plat) if k in index and index[k] in entities), None)

            # Compute canonical event_id BEFORE mutating counts/state (FIX-08 idempotency)
            stable_entity = resolved or raw_id
            explicit_iid = str(interaction_id or "").strip()
            if explicit_iid:
                event_id = explicit_iid if explicit_iid.startswith("rel-evt-") else f"rel-evt-{explicit_iid}"
                digest = hashlib.sha256(event_id.encode("utf-8")).hexdigest()[:16]
            else:
                digest = hashlib.sha256(
                    f"{stable_entity}\0{ts}\0{norm_plat}\0{direction}\0{clean}\0{ext_ref}\0{conv_id}\0{iss_id}\0{rep_to}".encode("utf-8")
                ).hexdigest()[:16]
                event_id = f"rel-evt-{digest}"

            if event_id in seen_events:
                existing_ev = copy.deepcopy(seen_events[event_id])
                existing_ent = copy.deepcopy(entities.get(existing_ev.get("entity_id") or stable_entity) or {})
                return {"schema": SCHEMA, "entity": existing_ent, "event": existing_ev, "duplicate": True}

            if not resolved:
                ids = _identities_from_token(raw_id, norm_plat)
                ent = _new_entity(raw_id, _primary_identity(ids) if ids else f"{norm_plat}:{raw_id}", now_iso)
                for key, plat, val in ids:
                    index[key] = raw_id
                    if plat != "contact_id":
                        ent["platforms"].setdefault(plat, val)
                ent["aliases"] = _merge_unique(ent["aliases"], [k for k, _, _ in ids])
                entities[raw_id], resolved = ent, raw_id
            else:
                ent = entities[resolved]
            if service_id:
                ent["service_ids"] = _merge_unique(ent["service_ids"], [service_id])
            if conv_id:
                ent["conversation_ids"] = _merge_unique(ent.get("conversation_ids") or [], [conv_id])
            ent["sources"] = _merge_unique(ent["sources"], ["interaction"])
            ent["interaction_count"] = int(ent.get("interaction_count") or 0) + 1
            ent["last_touch"] = {
                "at": ts, "platform": norm_plat, "direction": direction,
                "summary": clean, "sentiment": sentiment, "external_ref": ext_ref,
                "conversation_id": conv_id, "issue_id": iss_id, "reply_to_id": rep_to,
            }
            event = {
                "schema": EVENT_SCHEMA,
                "event_id": event_id,
                "interaction_id": explicit_iid or event_id,
                "entity_id": resolved,
                "platform": norm_plat,
                "direction": direction,
                "delivery_status": "message_sent" if direction == "outbound" else "received",
                "summary": clean,
                "sentiment": sentiment,
                "feedback_tags": tags,
                "external_ref": ext_ref,
                "conversation_id": conv_id,
                "reply_to_id": rep_to,
                "issue_id": iss_id,
                "occurred_at": ts,
                "recorded_at": now_iso,
            }
            self.events_log.append(event)
            seen_events[event_id] = event

            if set(tags) & set(OPT_OUT_TAGS):
                ent["suppressed"], ent["relationship_stage"] = True, "do_not_contact"
                ent["suppression_reasons"] = _merge_unique(ent["suppression_reasons"], ["opt_out"])
            elif direction == "inbound" and _is_question_text(clean, tags):
                ent["open_questions"].append({
                    "id": q_target or f"evt:{event_id}",
                    "interaction_id": event_id,
                    "platform": norm_plat,
                    "summary": clean,
                    "opened_at": ts,
                    "external_ref": ext_ref,
                    "conversation_id": conv_id,
                    "issue_id": iss_id,
                    "status": "open",
                    "message_sent": False,
                    "answered_at": "",
                    "resolved_at": "",
                })
            elif direction == "outbound":
                # FIX-08: Only update questions explicitly linked by reply_to_id / question_id / issue_id / conversation_id / external_ref.
                has_explicit_link = bool(rep_to or q_target or iss_id or conv_id or ext_ref)
                if has_explicit_link:
                    for q in ent["open_questions"]:
                        if q.get("status") not in ("open", "message_sent", "answered"):
                            continue
                        if not self._question_matches_outbound(
                            q,
                            reply_to_id=rep_to,
                            question_id=q_target,
                            issue_id=iss_id,
                            conversation_id=conv_id,
                            external_ref=ext_ref,
                        ):
                            continue
                        q["message_sent"] = True
                        q["last_outbound_event_id"] = event_id
                        if res_state == "resolved":
                            q["status"] = "resolved"
                            q.setdefault("answered_at", ts)
                            if not q.get("answered_at"):
                                q["answered_at"] = ts
                            q["resolved_at"] = ts
                        elif res_state == "answered" and q.get("status") in ("open", "message_sent"):
                            q["status"] = "answered"
                            q["answered_at"] = ts
                        elif res_state == "message_sent" and q.get("status") == "open":
                            q["status"] = "message_sent"

            if tags or sentiment != "neutral":
                for tag in (tags or (["praise"] if sentiment == "positive" else ["pain"])):
                    ent["feedback_signals"].append({
                        "id": f"sig-{digest}-{tag}", "tag": tag, "sentiment": sentiment, "summary": clean,
                        "platform": norm_plat, "occurred_at": ts, "external_ref": ext_ref,
                        "issue_id": iss_id, "conversation_id": conv_id,
                    })
            if not ent.get("suppressed"):
                if set(tags) & set(ACTIVATION_TAGS):
                    ent["lifecycle_stage"] = "activation"
                    self._update_stage(ent, "active")
                elif "churn_risk" in tags or "churned" in tags:
                    ent["lifecycle_health"] = st = "churned" if "churned" in tags else "churn_risk"
                    self._update_stage(ent, st)
                elif "paid" in tags or "customer" in tags:
                    self._update_stage(ent, "customer")
                elif direction in ("inbound", "outbound"):
                    self._update_stage(ent, "engaged" if direction == "inbound" else "contacted")
            ent["updated_at"] = state["updated_at"] = now_iso
            self._save(state)
            return {"schema": SCHEMA, "entity": copy.deepcopy(ent), "event": event, "duplicate": False}

    def resolve_question(
        self,
        entity_id: str,
        *,
        question_id: Optional[str] = None,
        issue_id: Optional[str] = None,
        resolved_by: str = "",
        note: str = "",
        resolved_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Explicitly transition a specific open/answered question to ``resolved``."""
        qid = str(question_id or "").strip()
        iss = str(issue_id or "").strip()
        if not qid and not iss:
            raise ValueError("resolve_question requires question_id or issue_id")
        ts, now_iso = (_iso(_now(resolved_at)) if resolved_at else _iso()), _iso()
        with self._transaction():
            state = self.load()
            entities, index = state["entities"], state["identity_index"]
            raw_id = str(entity_id or "").strip()
            resolved = raw_id if raw_id in entities else index.get(raw_id)
            if not resolved or resolved not in entities:
                raise KeyError(f"entity not found: {entity_id!r}")
            ent = entities[resolved]
            matched = 0
            for q in ent.get("open_questions") or []:
                q_key = str(q.get("id") or "").strip()
                q_bare = q_key[4:] if q_key.startswith("evt:") else q_key
                if (qid and qid in {q_key, q_bare, str(q.get("interaction_id") or "").strip()}) or (
                    iss and str(q.get("issue_id") or "").strip() == iss
                ):
                    q["status"] = "resolved"
                    q["resolved_at"] = ts
                    if resolved_by:
                        q["resolved_by"] = str(resolved_by).strip()
                    if note:
                        q["resolution_note"] = str(note).strip()
                    matched += 1
            if matched == 0:
                raise KeyError(f"no matching question found for question_id={qid!r} issue_id={iss!r}")
            ent["updated_at"] = state["updated_at"] = now_iso
            self._save(state)
            return {"schema": SCHEMA, "entity": copy.deepcopy(ent), "resolved_count": matched}

    def _preferred_channel(self, entity: Dict[str, Any]) -> Tuple[str, str]:
        platforms = entity.get("platforms") or {}
        for plat in PLATFORM_PRIORITY:
            if platforms.get(plat):
                return plat, str(platforms[plat])
        return (next(iter(platforms.items())) if platforms else
                (str(entity.get("last_touch", {}).get("platform") or "unknown"), str(entity.get("canonical_identity") or entity["entity_id"])))

    def next_operational_tasks(self, now: Optional[str] = None, limit: int = 20) -> Dict[str, Any]:
        moment = _now(now)
        as_of, today = _iso(moment), moment.date().isoformat()
        sup_tokens = _suppression_tokens(gates.load_suppressions(self.data_dir))
        tasks, suppressed_skipped = [], 0
        for ent in self.load()["entities"].values():
            if ent.get("suppressed") or ent.get("relationship_stage") == "do_not_contact" or _entity_matches_suppression(ent, sup_tokens):
                suppressed_skipped += 1
                continue
            eid, (plat, target) = ent["entity_id"], self._preferred_channel(ent)
            open_qs = [q for q in ent.get("open_questions") or [] if q.get("status") == "open"]
            if open_qs:
                q = open_qs[-1]
                tasks.append(_make_task(f"task-q-{eid}", ent, "unanswered_question", 100, "high", q.get("platform") or plat, target,
                                        f"Unanswered user question: {q.get('summary', '')[:120]}", "Reply directly with concrete resolution and verify user unblock",
                                        [x.get("external_ref") or x.get("id") for x in open_qs], str(q.get("opened_at") or as_of)))
            if ent.get("relationship_stage") == "churn_risk" or ent.get("lifecycle_health") == "churn_risk":
                tasks.append(_make_task(f"task-churn-{eid}", ent, "churn_risk_intervention", 90, "high", plat, target,
                                        "Previously activated user is showing churn risk or silence", "Check in on workflow blockers and offer targeted onboarding help",
                                        [ent.get("last_touch", {}).get("external_ref") or eid], as_of))
            if due_items := [d for d in ent.get("due_followups") or [] if str(d.get("next_due") or "9999") <= today]:
                d = sorted(due_items, key=lambda x: str(x.get("next_due") or "9999"))[0]
                tasks.append(_make_task(f"task-fu-{eid}-{d['id']}", ent, "due_followup", 80, "medium", d.get("platform") or plat, target,
                                        f"Due {d['source']} ({d['stage']}) scheduled for {d['next_due']}", f"Execute scheduled follow-up ({d.get('note') or d['stage']})",
                                        [d["id"]], str(d["next_due"])))
            if (ent.get("lifecycle_stage") == "activation" or any(s.get("tag") in ACTIVATION_TAGS for s in ent.get("feedback_signals") or [])) and ent.get("relationship_stage") == "active" and not open_qs:
                tasks.append(_make_task(f"task-act-{eid}", ent, "activated_developer_onboarding", 70, "medium", plat, target,
                                        "Newly activated user reached first success; reinforce repeat usage", "Confirm second real workflow and capture setup friction", [eid], as_of))
            if praise := [s for s in ent.get("feedback_signals") or [] if s.get("sentiment") == "positive" or s.get("tag") in POSITIVE_ADVOCACY_TAGS]:
                tasks.append(_make_task(f"task-adv-{eid}", ent, "testimonial_or_case_study", 60, "low", praise[-1].get("platform") or plat, target,
                                        f"Positive feedback ready for testimonial/case-study: {praise[-1].get('summary', '')[:100]}",
                                        "Invite user to share a short quote or public workflow story",
                                        [praise[-1].get("external_ref") or praise[-1].get("id")], str(praise[-1].get("occurred_at") or as_of)))
        tasks.sort(key=lambda t: (-int(t["priority"]), str(t.get("due_at") or "9999"), t["entity_id"], t["task_type"]))
        return {"schema": TASK_SCHEMA, "as_of": as_of, "total": len(tasks), "suppressed_skipped": suppressed_skipped, "tasks": tasks[: max(0, int(limit))]}

    def export_askovo_feedback(self, service_id: Optional[str] = None) -> Dict[str, Any]:
        signals, seen, by_cat = [], set(), {c: 0 for c in FEEDBACK_EXPORT_TAGS}
        for ent in sorted(self.load()["entities"].values(), key=lambda r: r["entity_id"]):
            if service_id and service_id not in (ent.get("service_ids") or []):
                continue
            for sig in ent.get("feedback_signals") or []:
                tag = str(sig.get("tag") or "").lower()
                if not (cat := tag if tag in FEEDBACK_EXPORT_TAGS else ("pain" if sig.get("sentiment") == "negative" else "")):
                    continue
                by_cat[cat] += 1
                seen.add(ent["entity_id"])
                signals.append({"signal_id": sig.get("id") or "", "entity_id": ent["entity_id"], "entity_name": ent.get("name") or ent.get("canonical_identity"),
                                "category": cat, "tag": tag, "sentiment": sig.get("sentiment") or "neutral", "summary": sig.get("summary") or "",
                                "platform": sig.get("platform") or "", "occurred_at": sig.get("occurred_at") or "",
                                "external_ref": sig.get("external_ref") or "", "canonical_evidence": False})
        return {"schema": ASKOVO_FEEDBACK_SCHEMA, "exported_at": _iso(), "service_id": service_id or "", "target_consumer": "askovo",
                "summary": {"total_signals": len(signals), "entities_with_feedback": len(seen), "by_category": by_cat}, "signals": signals,
                "boundary": "Observed user objections, feature requests, and pain signals exported for Askovo demand validation; not canonical market prevalence or product decision."}

    def summary(self, now: Optional[str] = None) -> Dict[str, Any]:
        moment = _now(now)
        as_of, today = _iso(moment), moment.date().isoformat()
        entities = sorted(self.load()["entities"].values(), key=lambda r: r["entity_id"])
        by_stage, changed, open_issues, activated, testimonials, churn_risks = {}, [], [], [], [], []
        fb = {"objections": 0, "feature_requests": 0, "pain_signals": 0}
        for ent in entities:
            st, name = ent.get("relationship_stage") or "unknown", ent.get("name") or ent.get("canonical_identity")
            by_stage[st] = by_stage.get(st, 0) + 1
            if str(ent.get("last_touch", {}).get("at") or "").startswith(today) or str(ent.get("updated_at") or "").startswith(today):
                changed.append({"entity_id": ent["entity_id"], "name": name, "stage": st, "last_touch": ent.get("last_touch") or {}})
            open_issues.extend({"entity_id": ent["entity_id"], "name": name, "platform": q.get("platform"), "summary": q.get("summary"), "opened_at": q.get("opened_at")}
                               for q in ent.get("open_questions") or [] if q.get("status") == "open")
            if not ent.get("suppressed"):
                if ent.get("lifecycle_stage") == "activation" or any(s.get("tag") in ACTIVATION_TAGS for s in ent.get("feedback_signals") or []):
                    activated.append(ent["entity_id"])
                if any(s.get("sentiment") == "positive" or s.get("tag") in POSITIVE_ADVOCACY_TAGS for s in ent.get("feedback_signals") or []):
                    testimonials.append(ent["entity_id"])
                if st == "churn_risk" or ent.get("lifecycle_health") == "churn_risk":
                    churn_risks.append(ent["entity_id"])
            for s in ent.get("feedback_signals") or []:
                tag = str(s.get("tag") or "")
                fb["objections"] += int(tag == "objection")
                fb["feature_requests"] += int(tag == "feature_request")
                fb["pain_signals"] += int(tag in ("pain", "bug", "usability") or (tag not in ("objection", "feature_request") and s.get("sentiment") == "negative"))
        next_tasks = self.next_operational_tasks(now=as_of, limit=10)
        return {
            "schema": SCHEMA, "as_of": as_of, "date": today,
            "headline": f"{len(entities)} relationships tracked ({len(changed)} changed on {today}); {len(open_issues)} open issues, {len(churn_risks)} churn-risk, {len(activated)} activated developers, {next_tasks['total']} next tasks queued.",
            "relationships": {"total": len(entities), "suppressed": sum(1 for e in entities if e.get("suppressed")), "by_stage": by_stage, "changed_today": changed},
            "open_issues": {"count": len(open_issues), "items": open_issues},
            "growth_opportunities": {"activated_developers": activated, "testimonial_candidates": testimonials, "churn_risk_users": churn_risks},
            "feedback_highlights": fb, "queued_next": next_tasks["tasks"], "suppressed_skipped": next_tasks["suppressed_skipped"],
        }


def register_cli(sub) -> None:
    msub = sub.add_parser("memory", help="跨渠道业务关系记忆与事件驱动运营任务").add_subparsers(dest="memory_action", required=True)
    for name, h in (("sync", "同步关系记忆"), ("tasks", "生成运营任务"), ("summary", "关系记忆摘要"), ("export-feedback", "导出 Askovo 反馈")):
        p = msub.add_parser(name, help=h)
        if name in ("sync", "export-feedback"): p.add_argument("--service-id", default="")
        if name in ("sync", "tasks", "summary"): p.add_argument("--now", default="")
        if name == "tasks": p.add_argument("--limit", type=int, default=20)
        if name == "export-feedback": p.add_argument("--out", default="")
    r = msub.add_parser("record", help="记录一次真实用户互动并更新实体状态")
    for flag, kw in (("--entity", {"dest": "entity_id", "required": True}), ("--platform", {"required": True}),
                     ("--direction", {"required": True, "choices": list(DIRECTIONS)}), ("--summary", {"required": True}),
                     ("--sentiment", {"default": "neutral", "choices": list(SENTIMENTS)}), ("--tags", {"dest": "feedback_tags", "default": ""}),
                     ("--external-ref", {"default": ""}), ("--occurred-at", {"default": ""}), ("--service-id", {"default": ""})):
        r.add_argument(flag, **kw)


def handle_cli(args, data_dir) -> Dict[str, Any]:
    store, action = RelationshipMemoryStore(data_dir), getattr(args, "memory_action", "")
    if action == "sync": return store.sync_from_stores(service_id=getattr(args, "service_id", "") or None, now=getattr(args, "now", "") or None)
    if action == "tasks": return store.next_operational_tasks(now=getattr(args, "now", "") or None, limit=int(getattr(args, "limit", 20) or 20))
    if action == "summary": return store.summary(now=getattr(args, "now", "") or None)
    if action == "export-feedback": return store.export_askovo_feedback(service_id=getattr(args, "service_id", "") or None)
    if action == "record":
        raw = getattr(args, "feedback_tags", None)
        tags = [t.strip() for t in raw.split(",") if t.strip()] if isinstance(raw, str) else (list(raw) if isinstance(raw, list) else None)
        return store.record_interaction(
            getattr(args, "entity_id", ""), platform=getattr(args, "platform", ""), direction=getattr(args, "direction", ""),
            summary=getattr(args, "summary", ""), sentiment=getattr(args, "sentiment", "neutral") or "neutral",
            feedback_tags=tags, external_ref=getattr(args, "external_ref", "") or None,
            occurred_at=getattr(args, "occurred_at", "") or None, service_id=getattr(args, "service_id", "") or None)
    raise ValueError(f"未知 memory 动作: {action}")
