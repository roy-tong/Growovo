from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "mkt.py"

# `ovo-acceptance` 是族级共享运行时，在 `代码仓库/` 上面两层。Growovo 可以单独
# 安装（pip / wheel），所以它不在时整个文件不该失败；在的时候必须真跑一遍。
FAMILY_ACCEPTANCE = ROOT.parents[2] / "ovo-acceptance"


class NativeCaseEntryTests(unittest.TestCase):
    def test_case_list_delegates_to_shared_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            registry = Path(directory) / "cases.jsonl"
            registry.write_text(json.dumps({"case_id": "DEMO-CASE", "title": "Demo", "product": "Growovo", "status": "delivered"}) + "\n", encoding="utf-8")
            acceptance = Path(directory) / "acceptance"
            package = acceptance / "ovo_acceptance"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "casebook.py").write_text(
                "import os\nfrom pathlib import Path\n"
                "def main(argv=None):\n"
                "    print(Path(os.environ['OVO_CASE_REGISTRY']).read_text(encoding='utf-8'), end='')\n"
                "    return 0\n", encoding="utf-8")
            env = os.environ.copy()
            env["OVO_CASE_REGISTRY"] = str(registry)
            env["OVO_ACCEPTANCE_HOME"] = str(acceptance)
            result = subprocess.run([sys.executable, str(CLI), "case", "list"], env=env, text=True, capture_output=True)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("DEMO-CASE", result.stdout)

    @unittest.skipUnless((FAMILY_ACCEPTANCE / "ovo_acceptance" / "casebook.py").is_file(),
                         "ovo-acceptance 不在，Growovo 单独安装中")
    def test_case_list_runs_against_the_real_family_runtime(self) -> None:
        """上一条用的是桩：桩只能证明"把 argv 转发出去"。

        真正会坏的是**和真运行时的约定**——真实 `casebook` 的输出列序、
        参数名，以及 `ovo-acceptance` 到底在哪一层。这里用真运行时跑一次，
        并且**不设 `OVO_ACCEPTANCE_HOME`**，所以同时锁住路径解析：以前
        `mkt case` 靠 `BASE.parents[2]` 定位，在 `git worktree`、
        `临时工作区/<agent>/` 里层级一变就报"运行时未找到"。
        """
        with tempfile.TemporaryDirectory() as directory:
            registry = Path(directory) / "cases.jsonl"
            registry.write_text(json.dumps({
                "case_id": "DEMO-CASE", "product": "Growovo", "status": "delivered",
                "title": "Demo",
            }) + "\n", encoding="utf-8")
            env = os.environ.copy()
            env["OVO_CASE_REGISTRY"] = str(registry)
            env.pop("OVO_ACCEPTANCE_HOME", None)
            result = subprocess.run([sys.executable, str(CLI), "case", "list"],
                                    env=env, text=True, capture_output=True)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("DEMO-CASE\tGrowovo\tdelivered\tDemo", result.stdout)


if __name__ == "__main__":
    unittest.main()
