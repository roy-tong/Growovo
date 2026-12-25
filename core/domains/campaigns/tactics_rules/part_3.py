from __future__ import annotations
from datetime import date
from typing import Any, Dict, List, Optional

FORBIDDEN: List[Dict[str, str]] = [
    {"id": "buy-audience", "name": "买粉买量",
     "why": "粉丝清零+长期限流；自家买星事故：92+42+13 颗星全部污染归因",
     "evidence": "自家事故复盘 + 语料多篇证伪"},
    {"id": "scripted-engagement", "name": "脚本自动互动/批量自动回复",
     "why": "X 明确反对自动化，批量回复是封号路径；平台已清理百万级托管账号",
     "evidence": "语料（xiaohongshu）：'用 AI 批量发帖是封号最快的方式'"},
    {"id": "ai-hosting", "name": "AI 全托管账号",
     "why": "平台批量处置托管账号；AI 生成内容必须显式标识后人工把关",
     "evidence": "语料：120 万个托管账号被处置"},
    {"id": "contact-in-comments", "name": "评论区/私信直接留联系方式",
     "why": "新规后按行为判罚不按字面判罚，谐音缩写藏图全部识别，关联账号连坐",
     "evidence": "语料（xiaohongshu）2026-10-18 新规解读多篇"},
    {"id": "same-content-carpet", "name": "同一段内容原样铺多个问题/平台",
     "why": "知乎会清空全部回答；各平台查重判搬运",
     "evidence": "语料（zhihu）运营攻略明确警告"},
    {"id": "vote-solicitation", "name": "拉票/互赞环",
     "why": "社区用高精度识别协同投票，短暂登顶后按垃圾处理",
     "evidence": "HN/PH/Reddit 社区案例多篇"},
    {"id": "cold-dm-blast", "name": "群发模板私信",
     "why": "回复率约 2% 且是举报素材；先在公开场合互动养熟再私信",
     "evidence": "Teract：冷私信 2% vs 互动养熟后 18%"},
    {"id": "engagement-pods", "name": "互动小组（pods/协同放大）",
     "why": "X 排名系统已明确检测并惩罚 pods、购买互动、协同放大——早期互动信号"
            "异常是最显眼的红旗，恰好打在战术最依赖的测试窗口上",
     "evidence": "2024-25 多轮学术审计（120 个 sock-puppet、6 周推荐流审计）施压平台收紧"},
    {"id": "fake-scarcity", "name": "表演性稀缺（无真实约束的人为稀缺）",
     "why": "稀缺剧本的杠杆全部抵押在'叙事真实性'上：被用户识破即信任崩塌"
            "（OnePlus 邀请制被斥为 cynical attempt，次年放弃）",
     "evidence": "Robinhood/Monzo/Superhuman（有真实理由）成功 vs OnePlus（无理由）反噬的对照"},
    {"id": "llms-txt-aeo", "name": "llms.txt 作为 AI 可见性手段",
     "why": "大样本实测（94,614 个 URL）显示 llms.txt 与 AI 引用频率零相关，约 97% "
            "的 llms.txt 未收到任何 AI 爬虫使用；无主流 AI 助手确认读取",
     "evidence": "ALLMO.ai 94,614 URL 研究；CueScout 537 SaaS 站测试；Google 官方表态几乎无用"},
    {"id": "gpt-store-as-revenue", "name": "把 GPT Store 当收入渠道",
     "why": "分布极端头重脚轻：约 90% 的 GPT 不到 100 次对话，创作者多数月入 "
            "$100-500 封顶——它只配当零成本漏斗顶部，不配当收入预期",
     "evidence": "Su et al. 2025（ACM，75.5 万 GPT 追踪）；Wired 2024-10 开发者报道"},
]


