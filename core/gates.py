#!/usr/bin/env python3
"""发送门禁（架构文档 §5）——只放行/拒绝，绝不改写内容。

来源：newoutreach 五门禁（449 空正文事故复盘）+ xdm.py 消息纪律。
"""
import json
import re
from pathlib import Path

# xdm 教训：触达文本禁 em/en dash（AI 味标记，实测拉低回复率）
DEFAULT_FORBIDDEN = ["\u2014", "\u2013"]

# 占位符残留 = 千人千面没做完，坚决不放行（449 事故同族风险）
PLACEHOLDER_RE = re.compile(
    r"\{\{[^}{]*\}\}"          # {{name}} 双花括号
    r"|\{[a-z][a-z0-9_]{1,19}\}"  # {name} 单花括号（模板没渲染就发出去，人会收到 {name}）
    r"|\[NAME\]|\[TODO[^\]]*\]|\[COMPANY\]|<NAME>"
)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class GateError(Exception):
    """拒绝原因完整写在 message 里；这是逐条正常结果，不是系统错误。"""


def check_content(text, *, max_len=None, min_len=1, forbidden=DEFAULT_FORBIDDEN, label=""):
    if text is None or not text.strip():
        raise GateError(f"{label}内容为空")
    if len(text) < min_len:
        raise GateError(f"{label}内容短于下限 {min_len}")
    if max_len is not None and len(text) > max_len:
        raise GateError(f"{label}内容 {len(text)} 字符超上限 {max_len}")
    for ch in forbidden:
        if ch in text:
            raise GateError(f"{label}内容含禁用字符（em/en dash）")
    m = PLACEHOLDER_RE.search(text)
    if m:
        raise GateError(f"{label}内容含占位符残留: {m.group(0)!r}")


def check_target(channel, target, action=""):
    if action == "publish" and channel != "email":
        return str(target or "").strip()
    if not target or not str(target).strip():
        raise GateError("目标为空")
    t = str(target).strip()
    if channel == "email":
        if not EMAIL_RE.match(t):
            raise GateError(f"email 格式不合法: {t}")
    elif channel == "x":
        if not (t.startswith("@") or t.startswith("tweet:") or t.startswith("http")):
            raise GateError(f"X 目标应为 @handle、tweet:url 或推文 URL: {t}")
    elif channel == "reddit":
        if not (t.startswith("u/") or t.startswith("t3_") or t.startswith("http")):
            raise GateError(f"Reddit 目标应为 u/、t3_ 或 URL: {t}")
    elif channel == "linkedin":
        if not t.startswith("https://www.linkedin.com"):
            raise GateError(f"LinkedIn 目标应为 profile URL: {t}")
    elif channel == "github":
        repository = action == "publish" and re.match(r"^[\w.-]+/[\w.-]+$", t)
        conversation = re.match(r"^(?:issue|discussion):[\w.-]+/[\w.-]+#\d+$", t)
        if not (repository or conversation):
            raise GateError(f"GitHub 目标应为 owner/repo、issue:owner/repo#N 或 discussion:owner/repo#N: {t}")
    elif channel == "hn":
        if not (t.startswith("item:") or t.startswith("hn:submit:")
                or t.startswith("https://news.ycombinator.com")):
            raise GateError(f"HN 目标应为 item:N、hn:submit:… 或 news.ycombinator.com URL: {t}")
    elif channel == "douyin":
        # reply 的目标是视频：ID、video: 前缀或抖音视频链接；publish 的视频源
        # 由适配器校验（本地文件或 video_id:<加密媒体ID>）。
        if not (t.isdigit() or t.startswith("video:") or t.startswith("video_id:")
                or ("douyin.com/video/" in t)):
            raise GateError(f"抖音目标应为视频 ID 或抖音视频链接: {t}")
    return t


def load_suppress(path):
    """抑制名单：每行一个目标（email/handle/url），# 注释与空行忽略。"""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return set()
    return {l.strip() for l in lines if l.strip() and not l.strip().startswith("#")}


class SuppressionIntegrityError(RuntimeError):
    """抑制源（contacts.jsonl）存在但无法可靠解析。

    把坏行当"没有 DNC"是 fail open：恰好损坏的那条 DNC 记录会被发送门禁
    忽略。这里显式报错，让受影响的发送批次中止（G-4，review 2026-11-04）。
    """


def load_contact_suppressions(data_dir):
    """从 contacts.jsonl 读取 DNC / bounced 身份，作为发送门禁的统一抑制源。

    DNC 是联系人库的业务状态；发送门禁不能要求人工再抄一遍 suppress.txt。
    这里把该联系人的全部平台身份都视为抑制目标；文件缺失=未配置（空集），
    文件存在但坏行/坏 schema=SuppressionIntegrityError（fail closed）。
    """
    path = Path(data_dir) / "contacts.jsonl"
    if not path.is_file():
        return set()
    out = set()
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise SuppressionIntegrityError(
            "contacts.jsonl 不是合法 UTF-8（%s）；DNC 数据不可靠时拒绝当作空集"
            "继续发送，请修复后重试。" % exc) from exc
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SuppressionIntegrityError(
                "contacts.jsonl 第 %d 行不是合法 JSON：%s；坏行旁边的 DNC 记录"
                "会被静默丢弃（fail open），必须中止受影响的发送。" % (number, exc)
            ) from exc
        if not isinstance(rec, dict):
            raise SuppressionIntegrityError(
                "contacts.jsonl 第 %d 行不是 JSON 对象；无法判断该联系人是否"
                "需要抑制。" % number)
        # 字段不存在与字段类型错误分开判：`or {}` 会把空数组等假值非法数据
        # 洗成合法空对象，类型错误必须显式报错，不得静默放行（复核 2026-11-04）。
        state = rec.get("state")
        if state is not None and not isinstance(state, dict):
            raise SuppressionIntegrityError(
                "contacts.jsonl 第 %d 行 state 不是对象（得到 %s）；schema 漂移"
                "会让该联系人的 DNC/bounced 状态不可判读。"
                % (number, type(state).__name__))
        state = state or {}
        for flag in ("dnc", "bounced"):
            value = state.get(flag)
            if value is not None and not isinstance(value, bool):
                raise SuppressionIntegrityError(
                    "contacts.jsonl 第 %d 行 state.%s 不是布尔（得到 %s: %r）；"
                    "例如字符串 'false' 在 Python 里是真值，无法可靠判读抑制意图。"
                    % (number, flag, type(value).__name__, value))
        if not (state.get("dnc") or state.get("bounced")):
            continue
        platforms = rec.get("platforms")
        if platforms is not None and not isinstance(platforms, dict):
            raise SuppressionIntegrityError(
                "contacts.jsonl 第 %d 行 platforms 不是对象（得到 %s）；无法取出"
                "该 DNC 联系人应被抑制的平台身份。"
                % (number, type(platforms).__name__))
        platforms = platforms or {}
        out.update(str(v).strip() for v in platforms.values() if str(v or "").strip())
        for key in ("email", "handle", "target"):
            if rec.get(key):
                out.add(str(rec[key]).strip())
    return out


def load_protected_suppressions(data_dir):
    """受保护账号的持久抑制：state/protected-accounts.json 里的 handle。

    `mark_protected` 会同时写 protected-accounts.json 与 suppress.txt，但发送门禁
    此前只读后者。人工清理、迁移或只复制其中一份时，抑制会悄悄失效
    （2026-11-26 全量回归发现）。两处记录是同一事实的两份拷贝，这里都读。
    解析失败按 fail closed 处理，与 contacts.jsonl 一致。
    """
    path = Path(data_dir) / "state" / "protected-accounts.json"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set()
    except UnicodeDecodeError as exc:
        raise SuppressionIntegrityError(
            "protected-accounts.json 不是合法 UTF-8（%s）；无法确认受保护账号，"
            "中止受影响的发送。" % exc) from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SuppressionIntegrityError(
            "protected-accounts.json 不是合法 JSON（%s）；受保护账号会被静默"
            "放行，必须修复后重试。" % exc) from exc
    if not isinstance(payload, dict):
        raise SuppressionIntegrityError(
            "protected-accounts.json 顶层不是对象（得到 %s）；无法判读受保护账号。"
            % type(payload).__name__)
    accounts = payload.get("accounts")
    if accounts is not None and not isinstance(accounts, dict):
        raise SuppressionIntegrityError(
            "protected-accounts.json 的 accounts 不是对象（得到 %s）；"
            "无法判读受保护账号。" % type(accounts).__name__)
    out = set()
    for key, row in (accounts or {}).items():
        handle = str((row or {}).get("handle") or key or "").strip() if isinstance(row, dict) \
            else str(key or "").strip()
        if not handle:
            continue
        out.add(handle)
        out.add("@" + handle.lstrip("@"))
    return out


def load_suppressions(data_dir):
    """发送门禁的唯一抑制集合：suppress.txt ∪ contacts DNC/bounced ∪ 受保护账号。"""
    data = Path(data_dir)
    return (load_suppress(data / "suppress.txt")
            | load_contact_suppressions(data)
            | load_protected_suppressions(data))


class Gate:
    def __init__(self, ledger=None, suppress=None):
        self.ledger = ledger
        self.suppress = set(suppress or ())

    def check(self, *, channel, action, target, campaign=None, content=None,
              max_len=None, dedupe=True):
        """依次过五关；任何一关不过抛 GateError（调用方记 rejected，继续下一条）。"""
        target = check_target(channel, target, action)
        if target in self.suppress:
            raise GateError(f"目标在抑制名单: {target}")
        if self.ledger is not None:
            if target in self.ledger.no_retry(channel):
                raise GateError(f"目标在渠道不重试名单（indeterminate/no-dm/bounced/suppressed）")
            if dedupe and campaign:
                if self.ledger.already(channel=channel, target=target, campaign=campaign):
                    raise GateError(f"同 campaign 已成功发过（防重发）")
        if content is not None:
            check_content(content, max_len=max_len, label=f"[{target}] ")
        return target
