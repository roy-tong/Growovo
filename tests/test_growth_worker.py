import tempfile
import unittest
from unittest import mock

from core import (growth_engagement, growth_execution, growth_experiments, growth_lifecycle,
                  growth_period_report, growth_runtime, growth_service, growth_worker)
from tests.test_growth_goals import goal


class GrowthWorkerTest(unittest.TestCase):
    def test_component_failure_is_isolated_and_heartbeat_persists(self):
        with tempfile.TemporaryDirectory() as data:
            github = mock.Mock()
            github.sync_community_interactions.return_value = []
            gmail = mock.Mock()
            gmail.full_sync.side_effect = RuntimeError("mailbox unavailable")
            with mock.patch("core.github_app.GitHubAppClient.from_env", return_value=github), \
                    mock.patch("core.gmail_api.GmailClient.from_env", return_value=gmail):
                result = growth_worker.run_once(
                    data, "svc-test", github_repo="o/r", gmail_sync=True)
            self.assertTrue(result["components"]["github"]["ok"])
            self.assertFalse(result["components"]["gmail"]["ok"])
            self.assertTrue(result["components"]["recovery"]["ok"])
            status = growth_worker.status(data, "svc-test")
            self.assertIn("last_run_at", status)
            self.assertFalse(status["components"]["gmail"]["ok"])

    def test_due_watch_is_renewed_before_pubsub_pull(self):
        with tempfile.TemporaryDirectory() as data:
            growth_runtime.save_connector_cursor(
                data, "gmail", "default", "svc-test",
                {"history_id": "10", "watch_expiration": "1"})
            client = mock.Mock()
            client.watch.return_value = {"historyId": "10", "expiration": "1795489999999"}
            client.pubsub_pull.return_value = {"receivedMessages": []}
            with mock.patch("core.gmail_api.GmailClient.from_env", return_value=client), \
                    mock.patch("core.gmail_events.sync", return_value={"added": 0}):
                result = growth_worker.run_once(
                    data, "svc-test", watch_topic="projects/p/topics/t",
                    pubsub_subscription="projects/p/subscriptions/s")
            self.assertTrue(result["components"]["watch"]["ok"])
            self.assertTrue(result["components"]["pubsub"]["ok"])
            client.watch.assert_called_once_with("projects/p/topics/t")
            client.pubsub_pull.assert_called_once_with("projects/p/subscriptions/s")

    def test_continuous_cycles_keep_history_and_failure_after_restart(self):
        with tempfile.TemporaryDirectory() as data:
            self.assertTrue(hasattr(growth_worker, "history"), "worker history must be queryable")
            with mock.patch("core.growth_worker._now", side_effect=["2026-11-24T23:59:59+08:00", "2026-11-25T00:00:01+08:00"]):
                growth_worker.serve(data, "svc-test", interval_seconds=1, max_cycles=2)
            with mock.patch("core.growth_runtime.recover_expired", side_effect=RuntimeError("database temporarily unavailable")):
                growth_worker.serve(data, "svc-test", once=True)
            rows = growth_worker.history(data, "svc-test")
            self.assertEqual(3, len(rows))
            self.assertEqual([1, 2, 1], [row["cycle"] for row in rows])
            self.assertEqual(3, len({row["cycle_id"] for row in rows}))
            self.assertEqual("2026-11-24T23:59:59+08:00", rows[0]["last_run_at"])
            self.assertEqual("2026-11-25T00:00:01+08:00", rows[1]["last_run_at"])
            self.assertFalse(rows[-1]["components"]["recovery"]["ok"])
            self.assertFalse(growth_worker.status(data, "svc-test")["components"]["recovery"]["ok"])

    def test_concurrent_heartbeats_do_not_lose_cycle_history(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as data:
            self.assertTrue(hasattr(growth_worker, "history"), "worker history must be queryable")
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda _: growth_worker.run_once(data, "svc-test"), range(4)))
            self.assertEqual(4, len(growth_worker.history(data, "svc-test")))
            self.assertEqual(4, len({row["cycle_id"] for row in growth_worker.history(data, "svc-test")}))

    def test_restart_reconciles_frozen_attempt_without_second_write(self):
        with tempfile.TemporaryDirectory() as data:
            service = growth_service.start(data, goal())
            sid = service["id"]
            payload = {"target": "issue:owner/repo#1", "text": "Original answer",
                       "channels": {"github": {"api": True}}}
            with mock.patch("core.action_runner.run_action",
                            return_value={"result": "indeterminate", "evidence": ""}) as send:
                growth_execution.run(data, sid, "github-engage", by="worker-a", payload=payload)
                comment = {"id": 9, "html_url": "https://github.com/owner/repo/issues/1#issuecomment-9"}
                with mock.patch("channels.github.find_replies", return_value=[comment]) as read:
                    got = growth_worker.run_once(data, sid)
                    growth_worker.run_once(data, sid)
                self.assertEqual(1, send.call_count)
                self.assertEqual(1, read.call_count)
            action = next(row for row in growth_service.load(data, sid)["actions"]
                          if row["id"] == "github-engage")
            self.assertEqual("completed", action["status"])
            self.assertEqual("verified", action["completion"]["kind"])
            self.assertEqual("Original answer", action["attempt_payload"]["text"])
            self.assertEqual(1, len(growth_runtime.attempts(data, sid)))
            self.assertTrue(got["components"]["reconciliation"]["ok"])

    def test_offline_inbound_to_verified_activation_lifecycle_and_report(self):
        with tempfile.TemporaryDirectory() as data:
            service = growth_service.start(data, goal())
            sid = service["id"]
            inbound = {"source": "github", "external_id": "comment-1", "author": "alice",
                       "actor_id": "alice", "body": "How do I run the demo?",
                       "url": "https://github.com/owner/repo/issues/1#issuecomment-1",
                       "received_at": "2026-11-23T22:00:00+08:00", "existing_user": True}
            growth_engagement.import_interactions(data, sid, [inbound])
            conversation = growth_engagement.list_conversations(data, sid)[0]
            growth_engagement.draft(data, sid, conversation["id"], "Run python3 mkt.py demo", by="tester")
            payload = {"target": "issue:owner/repo#1", "text": "Run python3 mkt.py demo",
                       "channels": {"github": {"api": True}}}
            with mock.patch("core.action_runner.run_action",
                            return_value={"result": "indeterminate", "evidence": ""}) as send:
                growth_execution.run(data, sid, "github-engage", by="worker-a", payload=payload)
                receipt = "https://github.com/owner/repo/issues/1#issuecomment-9"
                with mock.patch("channels.github.find_replies",
                                return_value=[{"id": 9, "html_url": receipt}]):
                    growth_worker.run_once(data, sid)
                self.assertEqual(1, send.call_count)
            committed = growth_engagement.record_terminal(
                data, sid, conversation["id"], "committed", by="tester", receipt_ref=receipt)
            self.assertEqual("verified", committed["completion"]["kind"])
            growth_experiments.create(data, sid, {
                "id": "activation", "hypothesis": "verified product use", "primary_metric": "activation",
                "target": 1, "window": service["goal"]["window"], "stop_rule": "missing evidence",
            })
            growth_experiments.observe(data, sid, "activation", [{
                "id": "activation-1", "type": "activation", "subject": "u1", "source": "product",
                "at": "2026-11-23T23:00:00+08:00", "source_ref": "product://events/activation-1",
                "verification": {"status": "verified", "method": "product_database_export",
                                 "ref": "buyer-controlled-export-1"},
            }])
            lifecycle = growth_lifecycle.project(
                data, sid, now="2026-11-24T00:00:00+08:00",
                identity_map={"product:u1": "github:alice"})
            contact = next(row for row in lifecycle["contacts"] if row["subject_id"] == "github:alice")
            self.assertEqual("activation", contact["stage"])
            report = growth_period_report.build(
                data, sid, start="2026-11-23T00:00:00+08:00", end="2026-11-25T00:00:00+08:00",
                identity_map={"product:u1": "github:alice"})
            self.assertEqual(1, report["business_observations"]["activation_contacts"])
            self.assertEqual(0, report["business_observations"]["unqualified_events"])


if __name__ == "__main__":
    unittest.main()
