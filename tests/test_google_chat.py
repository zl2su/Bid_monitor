"""Google Chat 웹훅 메시지 형식, 전송, 시크릿 미설정 건너뛰기, 실패 안전, 로그 가림을 확인한다."""
import json
import os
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
WEBHOOK_2 = (
    "https://chat.googleapis.com/v1/spaces/BBBB5678/messages"
    "?key=AIzaSyTESTKEYVALUE&token=SECONDTOKENVALUE"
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
        "deadline": "2026-12-24 00:00",
        "url": "https://www.g2b.go.kr/example/bid/R26BK1",
    }
    row.update(kw)
    return row


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload

    def json(self):
        return self._payload


class FormatGoogleChatMessageTest(unittest.TestCase):
    def test_zero_bids_is_empty(self):
        self.assertEqual(notify.format_google_chat_message([]), "")

    def test_lists_source_title_deadline_link_and_site(self):
        rows = [
            bid(source="NIA", title="공공클라우드 전환", deadline="2026-12-24 18:00",
                url="https://www.nia.or.kr/bid/1"),
            bid(source="IITP", title="AI 바우처 지원", deadline="", url=""),
        ]
        text = notify.format_google_chat_message(rows)
        self.assertTrue(text.startswith("[입찰공고 모니터] 신규 공고 2건\n"))
        self.assertIn("• [NIA] 공공클라우드 전환", text)
        self.assertIn("마감: 2026-12-24 18:00", text)
        self.assertIn("https://www.nia.or.kr/bid/1", text)
        self.assertIn("• [IITP] AI 바우처 지원", text)
        self.assertNotIn("마감: \n", text)
        self.assertIn(f"전체 공고 목록 보기: {notify.SITE_URL}", text)
        self.assertTrue(text.endswith(f"전체 공고 목록 보기: {notify.SITE_URL}"))
        self.assertLessEqual(len(text), notify.GOOGLE_CHAT_TEXT_LIMIT)
        self.assertNotIn("외 ", text)

    def test_omits_deadline_and_link_when_missing(self):
        text = notify.format_google_chat_message([
            bid(source="NIA", title="짧은 제목", deadline="", url=""),
        ])
        self.assertEqual(
            text,
            "[입찰공고 모니터] 신규 공고 1건\n"
            "\n"
            "• [NIA] 짧은 제목\n"
            "\n"
            f"전체 공고 목록 보기: {notify.SITE_URL}",
        )

    def test_empty_site_url_omits_label_and_url(self):
        original = notify.SITE_URL
        try:
            for empty in ("", "   ", None):
                notify.SITE_URL = empty
                text = notify.format_google_chat_message([
                    bid(source="NIA", title="짧은 제목", deadline="", url=""),
                ])
                self.assertEqual(
                    text,
                    "[입찰공고 모니터] 신규 공고 1건\n"
                    "\n"
                    "• [NIA] 짧은 제목",
                )
                self.assertNotIn("전체 공고 목록 보기", text)
        finally:
            notify.SITE_URL = original

    def test_truncates_many_bids_within_limit(self):
        rows = [
            bid(
                id=f"bid-{i}",
                base_no=str(i),
                source="나라장터",
                title=("아주 긴 공고 제목 " + str(i) + " ") * 8,
                url=f"https://www.g2b.go.kr/example/bid/{i}/" + ("x" * 80),
            )
            for i in range(80)
        ]
        text = notify.format_google_chat_message(rows)
        self.assertLessEqual(len(text), notify.GOOGLE_CHAT_TEXT_LIMIT)
        self.assertTrue(text.startswith("[입찰공고 모니터] 신규 공고 80건\n"))
        self.assertIn("외 ", text)
        self.assertTrue(text.endswith(f"전체 공고 목록 보기: {notify.SITE_URL}"))
        self.assertIn("• [나라장터] ", text)

    def test_clips_single_overlong_bid_within_limit(self):
        text = notify.format_google_chat_message([
            bid(source="NIA", title="가" * 5000, deadline="", url=""),
        ])
        self.assertLessEqual(len(text), notify.GOOGLE_CHAT_TEXT_LIMIT)
        self.assertTrue(text.startswith("[입찰공고 모니터] 신규 공고 1건\n"))
        self.assertTrue(text.endswith(f"전체 공고 목록 보기: {notify.SITE_URL}"))
        self.assertIn("…", text)


class ParseWebhookTest(unittest.TestCase):
    def test_single_url(self):
        env = {"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK}
        self.assertEqual(notify.parse_google_chat_webhooks(env), [WEBHOOK])

    def test_comma_and_newline(self):
        env = {"GOOGLE_CHAT_WEBHOOK_URL": f"{WEBHOOK}, {WEBHOOK_2}\n{WEBHOOK}"}
        self.assertEqual(notify.parse_google_chat_webhooks(env), [WEBHOOK, WEBHOOK_2])

    def test_plural_takes_precedence(self):
        env = {
            "GOOGLE_CHAT_WEBHOOK_URLS": WEBHOOK_2,
            "GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK,
        }
        self.assertEqual(notify.parse_google_chat_webhooks(env), [WEBHOOK_2])

    def test_empty_or_unset(self):
        self.assertEqual(notify.parse_google_chat_webhooks({}), [])
        self.assertEqual(notify.parse_google_chat_webhooks({"GOOGLE_CHAT_WEBHOOK_URL": "  "}), [])


class PendingPayloadTest(unittest.TestCase):
    def test_pending_keeps_deadline_and_url_for_chat(self):
        payload = notify.pending_payload([bid()])
        row = payload["bids"][0]
        self.assertEqual(row["deadline"], "2026-12-24 00:00")
        self.assertEqual(row["url"], "https://www.g2b.go.kr/example/bid/R26BK1")
        self.assertEqual(row["title"], "정보시스템 유지관리")


class GoogleChatSendTest(unittest.TestCase):
    def test_posts_plain_text_json(self):
        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
            return FakeResponse(200, {"name": "spaces/AAAA1234/messages/1"})

        body = notify.send_google_chat(WEBHOOK, "본문", post=post)
        self.assertEqual(body["name"], "spaces/AAAA1234/messages/1")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["url"], WEBHOOK)
        self.assertEqual(calls[0]["json"], {"text": "본문"})
        self.assertIn("application/json", calls[0]["headers"]["Content-Type"])

    def test_unset_or_empty_secret_skips_quietly(self):
        logs = []
        post = Mock(side_effect=AssertionError("호출 금지"))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([bid()], path=path)
            for env in ({}, {"GOOGLE_CHAT_WEBHOOK_URL": ""}, {"GOOGLE_CHAT_WEBHOOK_URL": "  \n"}):
                logs.clear()
                code = notify.main(env=env, post=post, pending_path=path, log=logs.append)
                self.assertEqual(code, 0)
        post.assert_not_called()
        self.assertFalse(any("[구글챗]" in line and "실패" in line for line in logs))

    def test_zero_pending_does_not_send(self):
        logs = []
        post = Mock(side_effect=AssertionError("호출 금지"))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([], path=path)
            code = notify.main(
                env={"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
                post=post,
                pending_path=path,
                log=logs.append,
            )
        self.assertEqual(code, 0)
        post.assert_not_called()
        self.assertTrue(any("신규 공고 없음" in line for line in logs))

    def test_sends_same_pending_new_bids(self):
        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append({"url": url, "json": json})
            return FakeResponse(200, {"name": "spaces/AAAA1234/messages/1"})

        logs = []
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending(
                [bid(source="NIA", title="오늘 클라우드", deadline="2026-12-23 18:00",
                     url="https://www.nia.or.kr/bid/today")],
                path=path,
            )
            code = notify.main(
                env={"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
                post=post,
                pending_path=path,
                log=logs.append,
            )
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["url"], WEBHOOK)
        text = calls[0]["json"]["text"]
        self.assertIn("[입찰공고 모니터] 신규 공고 1건", text)
        self.assertIn("• [NIA] 오늘 클라우드", text)
        self.assertIn("마감: 2026-12-23 18:00", text)
        self.assertIn("https://www.nia.or.kr/bid/today", text)
        self.assertIn(f"전체 공고 목록 보기: {notify.SITE_URL}", text)
        joined = "\n".join(logs)
        self.assertIn("전송 완료", joined)
        self.assertNotIn(WEBHOOK, joined)
        self.assertNotIn("AIzaSyTESTKEYVALUE", joined)
        self.assertNotIn("CHATTOKENVALUE", joined)
        self.assertNotIn("key=", joined)
        self.assertNotIn("token=", joined)

    def test_http_error_is_fail_safe_and_redacts_secrets(self):
        logs = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            raise RuntimeError(
                f"HTTPSConnectionPool: Max retries exceeded with url: {url} "
                f"key=AIzaSyTESTKEYVALUE token=CHATTOKENVALUE"
            )

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([bid(title="새 공고")], path=path)
            code = notify.main(
                env={"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
                post=post,
                pending_path=path,
                log=logs.append,
            )
        self.assertEqual(code, 0)
        joined = "\n".join(logs)
        self.assertIn("알림 실패", joined)
        self.assertNotIn(WEBHOOK, joined)
        self.assertNotIn("chat.googleapis.com", joined)
        self.assertNotIn("AIzaSyTESTKEYVALUE", joined)
        self.assertNotIn("CHATTOKENVALUE", joined)
        self.assertNotIn("key=", joined)
        self.assertNotIn("token=", joined)

    def test_http_status_error_does_not_raise(self):
        logs = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            return FakeResponse(400, {"error": {"message": "Message is longer than 4096 characters"}})

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([bid()], path=path)
            code = notify.main(
                env={"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
                post=post,
                pending_path=path,
                log=logs.append,
            )
        self.assertEqual(code, 0)
        self.assertTrue(any("알림 실패" in line for line in logs))

    def test_google_chat_failure_does_not_block_kakao(self):
        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(url)
            if url == notify.TOKEN_URL:
                return FakeResponse(200, {"access_token": "access-1"})
            if url == notify.MEMO_URL:
                return FakeResponse(200, {"result_code": 0})
            if url == WEBHOOK:
                raise RuntimeError(f"boom {WEBHOOK}")
            raise AssertionError(url)

        logs = []
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([bid(title="새 공고")], path=path)
            code = notify.main(
                env={
                    "KAKAO_REST_API_KEY": "rest-key",
                    "KAKAO_REFRESH_TOKEN": "refresh-1",
                    "GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK,
                },
                post=post,
                pending_path=path,
                log=logs.append,
            )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [notify.TOKEN_URL, notify.MEMO_URL, WEBHOOK])
        joined = "\n".join(logs)
        self.assertIn("[카카오] 수신자 1: 나에게 보내기 완료", joined)
        self.assertIn("[구글챗] 웹훅 1: 알림 실패", joined)
        self.assertNotIn(WEBHOOK, joined)
        self.assertNotIn("key=", joined)
        self.assertNotIn("token=", joined)

    def test_kakao_missing_still_sends_google_chat(self):
        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(url)
            self.assertEqual(url, WEBHOOK)
            return FakeResponse(200, {"name": "spaces/AAAA1234/messages/1"})

        logs = []
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([bid()], path=path)
            code = notify.main(
                env={"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK},
                post=post,
                pending_path=path,
                log=logs.append,
            )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [WEBHOOK])
        self.assertTrue(any("건너뜁니다" in line for line in logs))
        self.assertTrue(any("전송 완료" in line for line in logs))

    def test_kakao_still_runs_when_webhook_unset(self):
        calls = []

        def post(url, json=None, headers=None, timeout=None, data=None):
            calls.append(url)
            if url == notify.TOKEN_URL:
                return FakeResponse(200, {"access_token": "access-1"})
            if url == notify.MEMO_URL:
                payload = json_from_kakao(data)
                self.assertEqual(payload["object_type"], "text")
                return FakeResponse(200, {"result_code": 0})
            raise AssertionError("Google Chat은 호출되면 안 됩니다")

        logs = []
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([bid()], path=path)
            code = notify.main(
                env={"KAKAO_REST_API_KEY": "rest-key", "KAKAO_REFRESH_TOKEN": "refresh-1"},
                post=post,
                pending_path=path,
                log=logs.append,
            )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [notify.TOKEN_URL, notify.MEMO_URL])
        self.assertTrue(any("나에게 보내기 완료" in line for line in logs))
        self.assertFalse(any("[구글챗]" in line for line in logs))

    def test_redact_strips_webhook_key_and_token(self):
        env = {"GOOGLE_CHAT_WEBHOOK_URL": WEBHOOK}
        text = notify.redact(
            f"failed POST {WEBHOOK} key=AIzaSyTESTKEYVALUE token=CHATTOKENVALUE",
            env=env,
        )
        self.assertNotIn(WEBHOOK, text)
        self.assertNotIn("chat.googleapis.com", text)
        self.assertNotIn("AIzaSyTESTKEYVALUE", text)
        self.assertNotIn("CHATTOKENVALUE", text)
        self.assertNotIn("key=", text)
        self.assertNotIn("token=", text)


def json_from_kakao(data):
    return json.loads(data["template_object"])


if __name__ == "__main__":
    unittest.main()
