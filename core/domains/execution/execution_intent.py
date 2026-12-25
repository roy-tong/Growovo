from __future__ import annotations

CONFLICT_MESSAGE = "--go conflicts with --dry-run/--preview (execution intent is mutually exclusive)"


def resolve_go(go=None, dry_run=False, preview=False):
    if (dry_run or preview) and go:
        raise ValueError(CONFLICT_MESSAGE)
    if dry_run or preview:
        return False
    return True if go is None else bool(go)


def add_execution_arguments(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--go", action="store_true", default=None,
        help="显式标记 live 实跑（省略时默认也是 live，仍需通过授权与执行门；与 --dry-run/--preview 互斥）")
    preview_flags = ["--dry-run"] if "--preview" in parser._option_string_actions else ["--dry-run", "--preview"]
    group.add_argument(
        *preview_flags, dest="dry_run", action="store_true", default=False,
        help="只预演，不执行外部写动作、不初始化真实浏览器、不外联、不消耗真实额度")
