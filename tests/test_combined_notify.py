"""본 수집과 국내 수집 신규를 한 대기열에 모으고, 국내 수집만 한 통으로 알리는지 확인한다."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import notify


WEBHOOK = (
    "https://chat.googleapis.com/v1/spaces/AAAA1234/messages"
    "?key=AIzaSyTESTKEYVALUE&token=CHATTOKENVALUE"
)


def bid(**kw):
    row = {
        "id": "g2b-R26BK1-000",
        "source": "나라장터",
        "agency": "조달청",
        "title": "정보시스템 유지관리",
        "base_no": "R26BK1",
        "notice_no": "R26BK1-000",
        "prespec": False,
        "life": "active",
        "is_new": True,
        "deadline": "2026-12-24 18:00",
        "url": "https://www.g2b.go.kr/example/bid/R26BK1",
    }
    row.update(kw)
    return row


MONITOR_BID = bid(
    id="nia-today",
    source="NIA",
    title="오늘 클라우드 전환",
    base_no="nia-today",
    notice_no="",
    url="https://www.nia.or.kr/bid/today",
)
KR_BID = bid(
    id="iitp-today",
    source="IITP",
    title="오늘 ICT 사업",
    base_no="iitp-today",
    notice_no="",
    url="https://www.iitp.kr/bid/today",
)
BASELINE = bid()


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload

    def json(self):
        return self._payload


def detect(current, seen_ids, prev):
    return notify.detect_new_bids(current, seen_ids, prev, first_run=False)


class CombinedNotifyQueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pending = os.path.join(self.tmp.name, "pending_notify.json")
        self.notified = os.path.join(self.tmp.name, "notified.json")
        notify.write_pending([], path=self.pending)
        notify.save_notified(notify.empty_notified(), self.notified)

    def tearDown(self):
        self.tmp.cleanup()

    def accumulate(self, bids, updated="2026-12-24 10:10", kr_only=False):
        return notify.accumulate_pending(
            bids, updated=updated, kr_only=kr_only, path=self.pending, notified_path=self.notified,
        )

    def pending_ids(self):
        return [row["id"] for row in notify.pending_bids(notify.load_pending(self.pending))]

    def notified_ids(self):
        return list(notify.load_notified(self.notified).get("ids") or [])

    def send(self, post, env=None):
        logs = []
        code = notify.main(
            env=env if env is not None else {"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
            post=post,
            pending_path=self.pending,
            notified_path=self.notified,
            log=logs.append,
        )
        return code, logs

    def test_combined_alert_covers_monitor_and_kr_without_duplicates(self):
        seen = ["g2b-R26BK1-000"]
        prev = [BASELINE]
        monitor_found = detect([BASELINE, MONITOR_BID], seen, prev)
        self.assertEqual([r["id"] for r in monitor_found], ["nia-today"])
        self.accumulate(monitor_found, kr_only=False)
        seen_after_monitor = seen + ["nia-today"]
        prev_after_monitor = [BASELINE, MONITOR_BID]
        kr_found = detect([BASELINE, MONITOR_BID, KR_BID], seen_after_monitor, prev_after_monitor)
        self.assertEqual([r["id"] for r in kr_found], ["iitp-today"])
        self.accumulate(monitor_found + kr_found, updated="2026-12-24 10:20", kr_only=True)
        self.assertEqual(self.pending_ids(), ["nia-today", "iitp-today"])

        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(json["text"])
            return FakeResponse(200, {"name": "spaces/AAAA1234/messages/1"})

        code, logs = self.send(post)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        text = calls[0]
        self.assertIn("[입찰공고 모니터] 신규 공고 2건", text)
        self.assertIn("• [NIA] 오늘 클라우드 전환", text)
        self.assertIn("• [IITP] 오늘 ICT 사업", text)
        self.assertEqual(text.count("• [NIA] 오늘 클라우드 전환"), 1)
        self.assertEqual(text.count("• [IITP] 오늘 ICT 사업"), 1)
        self.assertIn(f"전체 공고 목록 보기: {notify.SITE_URL}", text)
        self.assertEqual(self.pending_ids(), [])
        self.assertEqual(sorted(self.notified_ids()), ["iitp-today", "nia-today"])
        self.assertTrue(any("알림 완료로 기록" in line for line in logs))

    def test_monitor_only_new_still_notifies_from_kr_fill(self):
        monitor_found = detect([BASELINE, MONITOR_BID], ["g2b-R26BK1-000"], [BASELINE])
        self.accumulate(monitor_found, kr_only=False)
        kr_found = detect(
            [BASELINE, MONITOR_BID],
            ["g2b-R26BK1-000", "nia-today"],
            [BASELINE, MONITOR_BID],
        )
        self.assertEqual(kr_found, [])
        self.accumulate(kr_found, updated="2026-12-24 10:20", kr_only=True)
        self.assertEqual(self.pending_ids(), ["nia-today"])

        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(json["text"])
            return FakeResponse(200, {"name": "ok"})

        code, _ = self.send(post)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertIn("[입찰공고 모니터] 신규 공고 1건", calls[0])
        self.assertIn("• [NIA] 오늘 클라우드 전환", calls[0])
        self.assertNotIn("IITP", calls[0])
        self.assertEqual(self.pending_ids(), [])
        self.assertEqual(self.notified_ids(), ["nia-today"])

    def test_kr_only_new_notifies_kr_bids(self):
        monitor_found = detect([BASELINE], ["g2b-R26BK1-000"], [BASELINE])
        self.assertEqual(monitor_found, [])
        self.accumulate(monitor_found, kr_only=False)
        kr_found = detect([BASELINE, KR_BID], ["g2b-R26BK1-000"], [BASELINE])
        self.assertEqual([r["id"] for r in kr_found], ["iitp-today"])
        self.accumulate(kr_found, updated="2026-12-24 10:20", kr_only=True)

        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(json["text"])
            return FakeResponse(200, {"name": "ok"})

        code, _ = self.send(post)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertIn("• [IITP] 오늘 ICT 사업", calls[0])
        self.assertNotIn("NIA", calls[0])
        self.assertEqual(self.notified_ids(), ["iitp-today"])

    def test_zero_new_stays_silent(self):
        self.accumulate([], kr_only=False)
        self.accumulate([], updated="2026-12-24 10:20", kr_only=True)
        post = Mock(side_effect=AssertionError("호출 금지"))
        code, logs = self.send(post)
        self.assertEqual(code, 0)
        post.assert_not_called()
        self.assertTrue(any("신규 공고 없음" in line for line in logs))
        self.assertEqual(self.pending_ids(), [])
        self.assertEqual(self.notified_ids(), [])

    def test_multi_monitor_runs_accumulate_without_duplicates(self):
        first = detect([BASELINE, MONITOR_BID], ["g2b-R26BK1-000"], [BASELINE])
        self.accumulate(first, updated="2026-12-24 10:10", kr_only=False)
        second_bid = bid(
            id="nipa-today",
            source="NIPA",
            title="오늘 데이터 플랫폼",
            base_no="nipa-today",
            notice_no="",
        )
        second = detect(
            [BASELINE, MONITOR_BID, second_bid],
            ["g2b-R26BK1-000", "nia-today"],
            [BASELINE, MONITOR_BID],
        )
        self.assertEqual([r["id"] for r in second], ["nipa-today"])
        self.accumulate(first + second, updated="2026-12-24 10:40", kr_only=False)
        self.accumulate(first + second, updated="2026-12-24 10:41", kr_only=False)
        self.assertEqual(self.pending_ids(), ["nia-today", "nipa-today"])

        kr_found = detect(
            [BASELINE, MONITOR_BID, second_bid, KR_BID],
            ["g2b-R26BK1-000", "nia-today", "nipa-today"],
            [BASELINE, MONITOR_BID, second_bid],
        )
        self.accumulate(kr_found, updated="2026-12-24 10:50", kr_only=True)
        self.assertEqual(self.pending_ids(), ["nia-today", "nipa-today", "iitp-today"])

        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(json["text"])
            return FakeResponse(200, {"name": "ok"})

        code, _ = self.send(post)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertIn("[입찰공고 모니터] 신규 공고 3건", calls[0])
        self.assertEqual(calls[0].count("• [NIA] 오늘 클라우드 전환"), 1)
        self.assertEqual(calls[0].count("• [NIPA] 오늘 데이터 플랫폼"), 1)
        self.assertEqual(calls[0].count("• [IITP] 오늘 ICT 사업"), 1)

    def test_state_persistence_after_notify_does_not_resend(self):
        self.accumulate([MONITOR_BID, KR_BID])
        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(json["text"])
            return FakeResponse(200, {"name": "ok"})

        self.send(post)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.pending_ids(), [])
        self.accumulate([MONITOR_BID, KR_BID], updated="2026-12-24 17:30")
        self.assertEqual(self.pending_ids(), [])
        post_again = Mock(side_effect=AssertionError("재전송 금지"))
        code, logs = self.send(post_again)
        self.assertEqual(code, 0)
        post_again.assert_not_called()
        self.assertTrue(any("신규 공고 없음" in line for line in logs))
        self.assertEqual(sorted(self.notified_ids()), ["iitp-today", "nia-today"])

        with open(self.pending, encoding="utf-8") as f:
            pending_disk = json.load(f)
        with open(self.notified, encoding="utf-8") as f:
            notified_disk = json.load(f)
        self.assertEqual(pending_disk.get("bids"), [])
        self.assertEqual(sorted(notified_disk.get("ids") or []), ["iitp-today", "nia-today"])

    def test_google_chat_failure_does_not_mark_notified(self):
        self.accumulate([MONITOR_BID, KR_BID])

        def post(url, json=None, headers=None, timeout=None, data=None):
            raise RuntimeError(f"boom {WEBHOOK}")

        code, logs = self.send(post)
        self.assertEqual(code, 0)
        self.assertEqual(self.pending_ids(), ["nia-today", "iitp-today"])
        self.assertEqual(self.notified_ids(), [])
        joined = "\n".join(logs)
        self.assertIn("알림 실패", joined)
        self.assertIn("대기열에 남겨", joined)
        self.assertNotIn(WEBHOOK, joined)

        calls = []

        def post_ok(url, json=None, headers=None, timeout=None, data=None):
            calls.append(json["text"])
            return FakeResponse(200, {"name": "ok"})

        code, _ = self.send(post_ok)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertIn("신규 공고 2건", calls[0])
        self.assertEqual(self.pending_ids(), [])
        self.assertEqual(sorted(self.notified_ids()), ["iitp-today", "nia-today"])

    def test_same_notice_key_is_not_queued_twice(self):
        first = bid(id="d2b-LGM0035-1", source="국방전자조달", base_no="LGM0035", notice_no="LGM0035")
        later = bid(id="d2b-LGM0035-2", source="국방전자조달", base_no="LGM0035", notice_no="LGM0035", title="차수 변경")
        self.accumulate([first])
        self.accumulate([later], updated="2026-12-24 10:40")
        self.assertEqual(self.pending_ids(), ["d2b-LGM0035-1"])

    def test_reconcile_keeps_unsent_remote_bids_after_local_ack(self):
        self.accumulate([MONITOR_BID])
        notify.mark_notified(
            [MONITOR_BID], updated="2026-12-24 10:20", pending_path=self.pending, notified_path=self.notified,
        )
        remote_pending = os.path.join(self.tmp.name, "remote_pending.json")
        notify.write_pending([MONITOR_BID, KR_BID], updated="2026-12-24 10:21", path=remote_pending)
        merged = notify.merge_pending_bids(
            notify.pending_bids(notify.load_pending(self.pending)),
            notify.pending_bids(notify.load_pending(remote_pending)),
            notified=notify.load_notified(self.notified),
        )
        self.assertEqual([row["id"] for row in merged], ["iitp-today"])

    def test_sync_ref_unions_remote_pending_and_notified(self):
        repo = self.tmp.name
        subprocess.check_call(["git", "init", "-b", "main"], cwd=repo, stdout=subprocess.DEVNULL)
        subprocess.check_call(["git", "config", "user.email", "test@example.test"], cwd=repo)
        subprocess.check_call(["git", "config", "user.name", "test"], cwd=repo)
        os.makedirs(os.path.join(repo, "data"), exist_ok=True)
        remote_pending = os.path.join(repo, "data", "pending_notify.json")
        remote_notified = os.path.join(repo, "data", "notified.json")
        notify.write_pending([KR_BID], updated="2026-12-24 10:20", path=remote_pending)
        notify.save_notified({"ids": ["nia-today"], "keys": ["NIA|nia-today"], "updated": "2026-12-24 10:15"}, remote_notified)
        subprocess.check_call(["git", "add", "data/pending_notify.json", "data/notified.json"], cwd=repo)
        subprocess.check_call(["git", "commit", "-m", "remote"], cwd=repo, stdout=subprocess.DEVNULL)

        self.accumulate([MONITOR_BID, KR_BID])
        merged = notify.sync_queue_with_ref(
            "HEAD",
            pending_path=self.pending,
            notified_path=self.notified,
            repo=repo,
        )
        self.assertEqual([row["id"] for row in merged], ["iitp-today"])
        self.assertEqual(self.pending_ids(), ["iitp-today"])
        self.assertEqual(self.notified_ids(), ["nia-today"])


if __name__ == "__main__":
    unittest.main()
