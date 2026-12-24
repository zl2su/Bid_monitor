"""국내 러너가 꺼졌을 때 대체 알림이 기다리고, 이미 보낸 공고는 다시 보내지 않는지 확인한다."""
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


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload

    def json(self):
        return self._payload


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += float(seconds)


class FallbackNotifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pending = os.path.join(self.tmp.name, "pending_notify.json")
        self.notified = os.path.join(self.tmp.name, "notified.json")
        notify.write_pending([], path=self.pending)
        notify.save_notified(notify.empty_notified(), self.notified)
        self.clock = FakeClock()

    def tearDown(self):
        self.tmp.cleanup()

    def pending_ids(self):
        return [row["id"] for row in notify.pending_bids(notify.load_pending(self.pending))]

    def notified_ids(self):
        return list(notify.load_notified(self.notified).get("ids") or [])

    def queue(self, bids, updated="2026-12-24 10:10"):
        notify.accumulate_pending(
            bids, updated=updated, path=self.pending, notified_path=self.notified,
        )

    def run_fallback(self, post, argv=None, fetch_fn=None, repo=None, fetch=False):
        logs = []
        code = notify.run_fallback(
            argv=argv or ["--fallback", "--wait-seconds", "120", "--poll-seconds", "60"],
            env={"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
            post=post,
            pending_path=self.pending,
            notified_path=self.notified,
            log=logs.append,
            repo=repo,
            sleep_fn=self.clock.sleep,
            monotonic_fn=self.clock.monotonic,
            fetch_fn=fetch_fn,
            fetch=fetch,
        )
        return code, logs

    def test_zero_pending_exits_without_waiting(self):
        post = Mock(side_effect=AssertionError("호출 금지"))
        code, logs = self.run_fallback(post)
        self.assertEqual(code, 0)
        post.assert_not_called()
        self.assertEqual(self.clock.sleeps, [])
        self.assertTrue(any("기다리지 않습니다" in line for line in logs))
        self.assertEqual(self.pending_ids(), [])
        self.assertEqual(self.notified_ids(), [])

    def test_already_notified_pending_is_treated_as_empty(self):
        notify.write_pending([MONITOR_BID], path=self.pending)
        notify.save_notified(
            {"ids": ["nia-today"], "keys": ["NIA|nia-today"], "updated": "2026-12-24 10:12"},
            self.notified,
        )
        post = Mock(side_effect=AssertionError("호출 금지"))
        code, logs = self.run_fallback(post)
        self.assertEqual(code, 0)
        post.assert_not_called()
        self.assertEqual(self.clock.sleeps, [])
        self.assertTrue(any("기다리지 않습니다" in line for line in logs))

    def test_offline_fallback_sends_remaining_and_marks_notified(self):
        self.queue([MONITOR_BID])
        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(json["text"])
            return FakeResponse(200, {"name": "ok"})

        code, logs = self.run_fallback(post)
        self.assertEqual(code, 0)
        self.assertEqual(self.clock.sleeps, [60, 60])
        self.assertEqual(len(calls), 1)
        self.assertIn("[입찰공고 모니터] 신규 공고 1건", calls[0])
        self.assertIn("• [NIA] 오늘 클라우드 전환", calls[0])
        self.assertIn(f"전체 공고 목록 보기: {notify.SITE_URL}", calls[0])
        self.assertEqual(self.pending_ids(), [])
        self.assertEqual(self.notified_ids(), ["nia-today"])
        self.assertTrue(any("대체 전송" in line or "미알림 1건을 보냅니다" in line for line in logs))

    def test_kr_fill_during_poll_skips_duplicate_send(self):
        self.queue([MONITOR_BID, KR_BID])
        post = Mock(side_effect=AssertionError("중복 전송 금지"))

        def sleep_and_kr_fill(seconds):
            self.clock.sleep(seconds)
            notify.mark_notified(
                [MONITOR_BID, KR_BID],
                updated="2026-12-24 10:13",
                pending_path=self.pending,
                notified_path=self.notified,
            )

        logs = []
        code = notify.run_fallback(
            argv=["--fallback", "--wait-seconds", "120", "--poll-seconds", "60"],
            env={"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
            post=post,
            pending_path=self.pending,
            notified_path=self.notified,
            log=logs.append,
            sleep_fn=sleep_and_kr_fill,
            monotonic_fn=self.clock.monotonic,
            fetch=False,
        )
        self.assertEqual(code, 0)
        post.assert_not_called()
        self.assertEqual(self.clock.sleeps, [60])
        self.assertTrue(any("이미 알림을 마쳐" in line for line in logs))
        self.assertEqual(self.pending_ids(), [])
        self.assertEqual(sorted(self.notified_ids()), ["iitp-today", "nia-today"])

    def test_final_refresh_sees_kr_fill_and_does_not_send(self):
        repo = self.tmp.name
        subprocess.check_call(["git", "init", "-b", "main"], cwd=repo, stdout=subprocess.DEVNULL)
        subprocess.check_call(["git", "config", "user.email", "test@example.test"], cwd=repo)
        subprocess.check_call(["git", "config", "user.name", "test"], cwd=repo)
        os.makedirs(os.path.join(repo, "data"), exist_ok=True)
        pending = os.path.join(repo, "data", "pending_notify.json")
        notified = os.path.join(repo, "data", "notified.json")
        notify.write_pending([MONITOR_BID], updated="2026-12-24 10:10", path=pending)
        notify.save_notified(notify.empty_notified(), notified)
        subprocess.check_call(["git", "add", "data/pending_notify.json", "data/notified.json"], cwd=repo)
        subprocess.check_call(["git", "commit", "-m", "queued"], cwd=repo, stdout=subprocess.DEVNULL)

        syncs = {"n": 0}
        real_sync = notify.sync_queue_with_ref

        def sync_then_kr_fill(ref, pending_path=None, notified_path=None, repo=None, **kwargs):
            syncs["n"] += 1
            # 대기 중에는 대기열이 남아 있고, 제한 시간 뒤 마지막 맞춤에서야 국내 수집이 반영된다.
            if syncs["n"] >= 4:
                notify.write_pending([], updated="2026-12-24 10:20", path=pending)
                notify.save_notified(
                    {"ids": ["nia-today"], "keys": ["NIA|nia-today"], "updated": "2026-12-24 10:20"},
                    notified,
                )
                subprocess.check_call(["git", "add", "data/pending_notify.json", "data/notified.json"], cwd=repo)
                subprocess.check_call(["git", "commit", "-m", "kr-fill"], cwd=repo, stdout=subprocess.DEVNULL)
            return real_sync(
                ref,
                pending_path=pending_path,
                notified_path=notified_path,
                repo=repo,
                **kwargs,
            )

        post = Mock(side_effect=AssertionError("중복 전송 금지"))
        logs = []
        original_sync = notify.sync_queue_with_ref
        notify.sync_queue_with_ref = sync_then_kr_fill
        try:
            code = notify.run_fallback(
                argv=["--fallback", "--sync-ref", "HEAD", "--wait-seconds", "120", "--poll-seconds", "60"],
                env={"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
                post=post,
                pending_path=pending,
                notified_path=notified,
                log=logs.append,
                repo=repo,
                sleep_fn=self.clock.sleep,
                monotonic_fn=self.clock.monotonic,
                fetch=False,
            )
        finally:
            notify.sync_queue_with_ref = original_sync
        self.assertEqual(code, 0)
        post.assert_not_called()
        self.assertGreaterEqual(syncs["n"], 4)
        self.assertTrue(any("이미 알림을 마쳐" in line for line in logs))
        self.assertEqual([row["id"] for row in notify.pending_bids(notify.load_pending(pending))], [])
        self.assertEqual(notify.load_notified(notified).get("ids"), ["nia-today"])

    def test_send_failure_does_not_mark_notified(self):
        self.queue([MONITOR_BID])

        def post(url, json=None, headers=None, timeout=None, data=None):
            raise RuntimeError(f"boom {WEBHOOK}")

        code, logs = self.run_fallback(
            post, argv=["--fallback", "--wait-seconds", "0", "--poll-seconds", "60"],
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.clock.sleeps, [])
        self.assertEqual(self.pending_ids(), ["nia-today"])
        self.assertEqual(self.notified_ids(), [])
        joined = "\n".join(logs)
        self.assertIn("알림 실패", joined)
        self.assertIn("대기열에 남겨", joined)
        self.assertNotIn(WEBHOOK, joined)

    def test_after_fallback_kr_fill_only_sends_new_kr_bids(self):
        self.queue([MONITOR_BID])
        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(json["text"])
            return FakeResponse(200, {"name": "ok"})

        code, _ = self.run_fallback(
            post, argv=["--fallback", "--wait-seconds", "0", "--poll-seconds", "60"],
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.notified_ids(), ["nia-today"])

        self.queue([MONITOR_BID, KR_BID], updated="2026-12-24 17:30")
        self.assertEqual(self.pending_ids(), ["iitp-today"])

        later = []

        def post_later(url, json=None, headers=None, timeout=None, data=None):
            later.append(json["text"])
            return FakeResponse(200, {"name": "ok"})

        send_code = notify.main(
            env={"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
            post=post_later,
            pending_path=self.pending,
            notified_path=self.notified,
            log=lambda *_: None,
        )
        self.assertEqual(send_code, 0)
        self.assertEqual(len(later), 1)
        self.assertIn("• [IITP] 오늘 ICT 사업", later[0])
        self.assertNotIn("NIA", later[0])
        self.assertEqual(self.pending_ids(), [])
        self.assertEqual(sorted(self.notified_ids()), ["iitp-today", "nia-today"])

    def test_pending_count_prints_unnotified_only(self):
        self.queue([MONITOR_BID, KR_BID])
        notify.mark_notified(
            [MONITOR_BID], updated="2026-12-24 10:12", pending_path=self.pending, notified_path=self.notified,
        )
        notify.write_pending([MONITOR_BID, KR_BID], path=self.pending)
        self.assertEqual(notify.pending_unnotified_count(self.pending, self.notified), 1)

        from io import StringIO
        from unittest.mock import patch

        buf = StringIO()
        with patch("sys.stdout", buf):
            code = notify.main(
                argv=["--pending-count"],
                pending_path=self.pending,
                notified_path=self.notified,
                log=lambda *_: None,
            )
        self.assertEqual(code, 0)
        self.assertEqual(buf.getvalue().strip(), "1")


if __name__ == "__main__":
    unittest.main()
