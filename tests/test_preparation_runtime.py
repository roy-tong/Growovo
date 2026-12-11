import hashlib
import json
import sys
import tempfile
import unittest

from tests.support_supply_fixture import write_family_facts
from pathlib import Path
from unittest import mock

from core import output_strategy
from core import preparation_runtime


def ready_items(strategy, wave_id):
    wave = next(row for row in strategy["waves"] if row["id"] == wave_id)
    items = []
    for product, allocation in wave["allocations"].items():
        for key, count in allocation.items():
            platform, action = key.split("/")
            for index in range(count):
                text = "%s %s %s %s" % (wave_id, product, key, index)
                sha = hashlib.sha256(text.encode()).hexdigest()
                target = {"audience": "目标角色", "context": "具体讨论"}
                if action == "reply":
                    target.update(url="https://example.test/%s/%s/%s" % (product, key, index),
                                  qualification={"persona": "目标角色"})
                elif action == "message":
                    target.update(handle="@%s%s%s" % (product, index, wave_id),
                                  url="https://x.com/%s" % product,
                                  qualification={"dm_open": True})
                content = {"text": text, "sha256": sha}
                if action == "publish":
                    content["review"] = {"reviewer": "my-taste", "verdict": "pass",
                                         "source_sha256": sha}
                items.append({
                    "id": "%s-%s-%s-%s" % (wave_id, product, key.replace("/", "-"), index),
                    "wave_id": wave_id, "product": product,
                    "platform": platform, "action": action,
                    "goal_ids": [strategy["outcomes"][product]["primary"]["id"]],
                    "target": target, "content": content,
                    "measurement": {"execution_event": "sent", "interaction_event": "reply",
                                    "business_event": "result"},
                })
    return items


class PreparationRuntimeTest(unittest.TestCase):
    def setUp(self):
        payload = json.loads(Path("examples/execution-strategy-300.json").read_text())
        self.strategy = output_strategy.compile_strategy(payload)
        self.tmp = tempfile.TemporaryDirectory()
        write_family_facts(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_preparation_starts_before_first_wave(self):
        calls = []
        def runner(task, strategy, state):
            calls.append(task["id"])
            return {"ok": True, "items": []}
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T19:00:00+08:00",
            runner=runner, max_tasks=2)
        self.assertEqual("preparing", result["wave_status"])
        self.assertEqual(["generate-original-titles", "mine-reply-topics"], calls)
        self.assertEqual(0, result["external_writes"])

    def test_shortage_is_reported_and_bounded(self):
        calls = []
        def runner(task, strategy, state):
            calls.append(task["id"])
            return {"ok": True, "items": []}
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T20:00:00+08:00",
            runner=runner, max_tasks=2)
        self.assertEqual("preparing", result["wave_status"])
        self.assertLessEqual(len(calls), 2)
        self.assertTrue(result["shortfall"])
        self.assertTrue(result["state"]["tasks"])

    def test_ready_wave_freezes_snapshot_and_resumes_after_receipt(self):
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["supply"] = {"w01": {"items": ready_items(self.strategy, "w01")}}
        state["waves"] = {"w01": {"status": "sent"}}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T20:00:00+08:00",
            runner=lambda *args: self.fail("发送前必须停止备料"), max_tasks=2)
        self.assertEqual("waiting_reconciliation", result["wave_status"])
        snapshot = result["snapshot"]
        before = snapshot["sha256"]
        snapshot["items"].append({"id": "unapproved"})
        stored = preparation_runtime.status(self.tmp.name, self.strategy, "w01")
        self.assertEqual(before, stored["snapshot"]["sha256"])
        self.assertEqual(30, len(stored["snapshot"]["items"]))
        done = preparation_runtime.mark_wave_reconciled(
            self.tmp.name, self.strategy, "w01")
        self.assertEqual("preparing", done["wave_status"])

    def test_over_supplied_wave_cannot_freeze_or_send(self):
        items = ready_items(self.strategy, "w01")
        extra = json.loads(json.dumps(items[0]))
        extra["id"] = "w01-unplanned-extra"
        items.append(extra)
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["supply"] = {"w01": {"items": items}}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T20:00:00+08:00",
            runner=lambda *args: self.fail("超配素材不能进入发送"), max_tasks=2)
        self.assertEqual("supply_scope_invalid", result["wave_status"])
        self.assertIsNone(result["snapshot"])
        self.assertEqual({"askovo/x/publish": 1}, result["surplus"])
        self.assertEqual(0, result["external_writes"])

    def test_duplicate_target_cannot_freeze_even_when_action_count_matches(self):
        items = ready_items(self.strategy, "w01")
        items[2] = json.loads(json.dumps(items[1]))
        items[2]["id"] = "w01-duplicate-target"
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["supply"] = {"w01": {"items": items}}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T20:00:00+08:00",
            runner=lambda *args: self.fail("重复目标不能进入发送"), max_tasks=2)
        self.assertEqual("supply_scope_invalid", result["wave_status"])
        self.assertEqual({}, result["surplus"])
        self.assertEqual(["duplicate_target"], result["scope_errors"])
        self.assertIsNone(result["snapshot"])

    def test_reconciled_duplicate_history_does_not_block_later_recovery(self):
        first = ready_items(self.strategy, "w01")
        second = ready_items(self.strategy, "w02")
        second[1]["target"] = json.loads(json.dumps(first[1]["target"]))
        third = ready_items(self.strategy, "w03")
        for item in third:
            if item["action"] == "reply":
                item["target"]["url"] += "/w03"
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["supply"] = {"w01": {"items": first}, "w02": {"items": second},
                           "w03": {"items": third}}
        state["waves"]["w01"] = {"status": "reconciled"}
        state["waves"]["w02"] = {"status": "reconciled"}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T19:00:00+08:00",
            runner=lambda *args: {"ok": True, "items": []}, max_tasks=1)
        self.assertNotEqual("supply_scope_invalid", result["wave_status"])
        self.assertEqual([], result["scope_errors"])

    def test_queue_ids_are_campaign_scoped_and_keep_strategy_ids(self):
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["supply"] = {"w01": {"items": ready_items(self.strategy, "w01")}}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T20:00:00+08:00",
            runner=lambda *args: self.fail("齐备时必须停止备料"), max_tasks=2)
        first = result["snapshot"]["items"][0]
        self.assertTrue(first["id"].startswith("ovo-night-300:"))
        self.assertNotEqual(first["id"], first["strategy_item_id"])
        self.assertEqual("ovo-night-300", first["campaign_id"])
        self.assertEqual("w01-askovo-x-publish-0", first["strategy_item_id"])

    def test_ready_future_wave_shifts_preparation_to_next_deficient_wave(self):
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["supply"] = {"w01": {"items": ready_items(self.strategy, "w01")}}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        calls = []
        def runner(task, strategy, state):
            calls.append(task["id"])
            return {"ok": True, "items": []}
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T19:00:00+08:00",
            runner=runner, max_tasks=1)
        self.assertEqual("w02", result["wave_id"])
        self.assertTrue(result["shortfall"])
        self.assertEqual(1, len(calls))

    def test_ready_unsent_wave_waits_for_exact_scope_approval(self):
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["supply"] = {"w01": {"items": ready_items(self.strategy, "w01")}}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T20:00:00+08:00",
            runner=lambda *args: self.fail("齐备时必须停止备料"), max_tasks=2)
        self.assertEqual("waiting_wave_approval", result["wave_status"])
        self.assertEqual(30, len(result["snapshot"]["items"]))
        first = result["snapshot"]["items"][0]
        self.assertIsInstance(first["target"], str)
        self.assertTrue(first["text"])
        self.assertTrue(first["actor"])

    def test_unknown_receipt_cannot_be_marked_reconciled(self):
        result = preparation_runtime.mark_wave_reconciled(
            self.tmp.name, self.strategy, "missing-wave")
        self.assertEqual("error", result["status"])

    def test_existing_review_keeps_eligibility_after_renaming(self):
        items = ready_items(self.strategy, "w01")
        items[0]["content"]["review"]["reviewer"] = "my-voice"
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["supply"] = {"w01": {"items": items}}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        result = preparation_runtime.status(self.tmp.name, self.strategy, "w01")
        self.assertEqual(30, result["eligible"])

    def test_stale_my_taste_review_does_not_make_supply_eligible(self):
        items = ready_items(self.strategy, "w01")
        items[0]["content"]["review"]["source_sha256"] = "stale"
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["supply"] = {"w01": {"items": items}}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        result = preparation_runtime.status(self.tmp.name, self.strategy, "w01")
        self.assertEqual(29, result["eligible"])
        self.assertTrue(result["shortfall"])

    def test_manual_wait_does_not_block_independent_miner(self):
        def runner(task, strategy, state):
            if task["runner"] == "manual":
                return {"ok": False, "waiting_input": True, "reason": "need writer"}
            return {"ok": True, "items": []}
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T19:00:00+08:00",
            runner=runner, max_tasks=2)
        self.assertEqual("waiting_input", result["state"]["tasks"]["generate-original-titles"]["status"])
        self.assertEqual("completed", result["state"]["tasks"]["mine-reply-topics"]["status"])

    def test_deferred_miner_returns_task_to_pending(self):
        """写窗口推迟不是失败：任务回 pending 等下一 tick，不落 blocked。

        `_ready_tasks` 只挑 ready/pending，落进 blocked 就再没有路径能拉回来，
        一次三分钟的写窗口会变成这一波备料永久停住。
        """
        def runner(task, strategy, state):
            if task["runner"] == "miner":
                return {"ok": False, "deferred": True, "items": [],
                        "reason": "wave_active", "waiting_for": ["recent_x_write"]}
            return {"ok": True, "items": []}
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T19:00:00+08:00",
            runner=runner, max_tasks=2)
        miner = result["state"]["tasks"]["mine-reply-topics"]
        self.assertEqual("pending", miner["status"])
        self.assertEqual("deferred", miner["attempts"][-1]["status"])
        self.assertEqual("wave_active", miner["attempts"][-1]["reason"])

    def test_miner_skip_is_propagated_as_deferred(self):
        """渠道判决要传出去：`skipped` 不能折叠成没有原因的 ok=False。"""
        task = {"id": "mine-reply-topics", "config": {"sources": ["x"]}}
        skipped = {"ok": False, "skipped": True, "reason": "wave_active",
                   "detail": "recent_x_write"}
        with mock.patch("core.supply_mine.mine_x", return_value=skipped):
            got = preparation_runtime._run_miner(self.tmp.name, task, self.strategy)
        self.assertTrue(got["deferred"])
        self.assertEqual("wave_active", got["reason"])
        self.assertEqual(["recent_x_write"], got["waiting_for"])

    def test_miner_failure_keeps_reason_and_is_not_deferred(self):
        task = {"id": "mine-reply-topics", "config": {"sources": ["x"]}}
        failed = {"ok": False, "reason": "identity_blocked"}
        with mock.patch("core.supply_mine.mine_x", return_value=failed):
            got = preparation_runtime._run_miner(self.tmp.name, task, self.strategy)
        self.assertFalse(got["ok"])
        self.assertFalse(got.get("deferred"))
        self.assertEqual("identity_blocked", got["reason"])

    def test_host_adapter_uses_declared_result_contract(self):
        adapter = {
            "schema": "growovo.host-adapter/1", "adapter_id": "test-writer",
            "version": "1", "producer_id": "test-producer",
            "argv": [sys.executable, "-c",
                     "import json,sys,pathlib; p=pathlib.Path(sys.argv[1]).parent/'result.json'; "
                     "p.write_text(json.dumps({'schema':'growovo.preparation-result/1',"
                     "'producer_id':'test-producer','items':[]}))"],
            "authorization": {"authorized_by": "tester"}, "timeout_seconds": 10,
        }
        task = {"id": "generate-original-titles", "_attempt_id": "attempt-1",
                "config": {"adapter": adapter}}
        result = preparation_runtime._run_host(self.tmp.name, task, self.strategy, {})
        self.assertTrue(result["ok"])
        self.assertEqual([], result["items"])

    def test_safety_stop_prevents_preparation_adapters(self):
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        state["safety_stop"] = {"reason": "429"}
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        result = preparation_runtime.advance(
            self.tmp.name, self.strategy, "2026-11-26T19:00:00+08:00",
            runner=lambda *args: self.fail("停止状态不能执行备料"))
        self.assertEqual("stopped", result["wave_status"])
        self.assertEqual(0, result["executed"])

    def test_changed_strategy_cannot_start_a_parallel_preparation_state(self):
        state = preparation_runtime.load_state(self.tmp.name, self.strategy)
        preparation_runtime.save_state(self.tmp.name, self.strategy, state)
        changed = json.loads(json.dumps(self.strategy))
        changed["items"] = [{"id": "unapproved-change"}]
        with self.assertRaisesRegex(ValueError, "strategy_changed"):
            preparation_runtime.load_state(self.tmp.name, changed)

    def test_host_recovers_existing_attempt_result_without_rerunning(self):
        root = Path(self.tmp.name) / "state" / "preparation-work" / "task" / "attempt-1"
        root.mkdir(parents=True)
        (root / "result.json").write_text(json.dumps({
            "schema": "growovo.preparation-result/1", "producer_id": "test-producer", "items": []}))
        adapter = {
            "schema": "growovo.host-adapter/1", "adapter_id": "test-writer",
            "version": "1", "producer_id": "test-producer",
            "argv": [sys.executable, "-c", "raise RuntimeError('must not rerun')"],
            "authorization": {"authorized_by": "tester"}, "timeout_seconds": 10,
        }
        task = {"id": "task", "_attempt_id": "attempt-1", "config": {"adapter": adapter}}
        result = preparation_runtime._run_host(self.tmp.name, task, self.strategy, {})
        self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()
