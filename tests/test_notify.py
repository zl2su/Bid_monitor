"""신규 공고 판정, 카카오 메시지 200자 형식, 토큰 갱신·전송을 확인한다."""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import notify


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
    }
    row.update(kw)
    return row


class DetectNewBidsTest(unittest.TestCase):
    def test_first_run_is_silent(self):
        current = [bid()]
        self.assertEqual(notify.detect_new_bids(current, [], [], first_run=True), [])

    def test_new_id_against_seen_and_previous_notices(self):
        previous = [bid()]
        current = [bid(), bid(id="nia-9", source="NIA", title="클라우드 전환", base_no="nia-9", notice_no="")]
        found = notify.detect_new_bids(current, ["g2b-R26BK1-000"], previous, first_run=False)
        self.assertEqual([r["id"] for r in found], ["nia-9"])

    def test_already_seen_id_is_not_new(self):
        current = [bid()]
        self.assertEqual(
            notify.detect_new_bids(current, ["g2b-R26BK1-000"], [bid()], first_run=False),
            [],
        )

    def test_order_change_is_not_a_new_bid(self):
        previous = [bid(id="d2b-LGM0035-1", source="국방전자조달", base_no="LGM0035", notice_no="LGM0035")]
        current = [bid(id="d2b-LGM0035-2", source="국방전자조달", base_no="LGM0035", notice_no="LGM0035", title="차수 변경")]
        found = notify.detect_new_bids(current, ["d2b-LGM0035-1"], previous, first_run=False)
        self.assertEqual(found, [])

    def test_cancelled_new_notice_is_skipped(self):
        current = [bid(id="g2b-new-000", base_no="NEW", life="cancelled")]
        self.assertEqual(notify.detect_new_bids(current, ["old"], [bid()], first_run=False), [])

    def test_rerun_after_seen_update_does_not_repeat(self):
        previous = [bid()]
        current = [bid(), bid(id="iitp-1", source="IITP", title="ICT 사업", base_no="1", notice_no="")]
        first = notify.detect_new_bids(current, ["g2b-R26BK1-000"], previous, first_run=False)
        self.assertEqual(len(first), 1)
        seen_after = ["g2b-R26BK1-000", "iitp-1"]
        second = notify.detect_new_bids(current, seen_after, current, first_run=False)
        self.assertEqual(second, [])

    def test_prespec_counts_as_new_notice(self):
        current = [bid(id="spec-R26BD9", source="나라장터", title="사전규격 서버", base_no="R26BD9", prespec=True)]
        found = notify.detect_new_bids(current, ["g2b-R26BK1-000"], [bid()], first_run=False)
        self.assertEqual([r["id"] for r in found], ["spec-R26BD9"])

    def test_newly_discovered_older_posted_is_not_alerted(self):
        current = [
            bid(),
            bid(
                id="nia-old", source="NIA", title="지난주 클라우드", base_no="nia-old",
                notice_no="", posted="2026-12-16", is_new=False,
            ),
        ]
        found = notify.detect_new_bids(current, ["g2b-R26BK1-000"], [bid()], first_run=False)
        self.assertEqual(found, [])

    def test_newly_discovered_is_new_is_alerted(self):
        current = [
            bid(),
            bid(
                id="nia-today", source="NIA", title="오늘 클라우드", base_no="nia-today",
                notice_no="", posted="2026-12-22", is_new=True,
            ),
        ]
        found = notify.detect_new_bids(current, ["g2b-R26BK1-000"], [bid()], first_run=False)
        self.assertEqual([r["id"] for r in found], ["nia-today"])

    def test_already_seen_is_new_is_not_realerted(self):
        today = bid(id="nia-today", source="NIA", title="오늘 클라우드", base_no="nia-today", notice_no="", is_new=True)
        current = [bid(), today]
        found = notify.detect_new_bids(
            current, ["g2b-R26BK1-000", "nia-today"], current, first_run=False,
        )
        self.assertEqual(found, [])

    def test_pending_file_keeps_only_is_new_discoveries(self):
        current = [
            bid(),
            bid(id="old-new", source="NIA", title="예전 게시", base_no="old-new", notice_no="", is_new=False),
            bid(id="today-new", source="IITP", title="오늘 게시", base_no="today-new", notice_no="", is_new=True),
        ]
        found = notify.detect_new_bids(current, ["g2b-R26BK1-000"], [bid()], first_run=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending_kakao.json")
            notify.write_pending(found, updated="2026-12-22 10:35", path=path)
            pending = notify.load_pending(path)
        self.assertEqual([r["id"] for r in pending.get("bids") or []], ["today-new"])


class FormatMessageTest(unittest.TestCase):
    def test_zero_bids_is_empty(self):
        self.assertEqual(notify.format_message([]), "")

    def test_one_to_three_lists_full_titles(self):
        rows = [
            bid(source="NIA", title="공공클라우드 전환"),
            bid(source="IITP", title="AI 바우처 지원"),
        ]
        text = notify.format_message(rows)
        self.assertEqual(
            text,
            "[입찰공고 모니터] 신규 공고 2건\n"
            "• [NIA] 공공클라우드 전환\n"
            "• [IITP] AI 바우처 지원",
        )
        self.assertLessEqual(len(text), 200)
        self.assertNotIn("…", text)

    def test_four_or_more_summarizes_by_agency(self):
        rows = [
            bid(source="나라장터", title="대표 공고명"),
            bid(source="나라장터", title="두번째", id="b2", base_no="2"),
            bid(source="국방부", title="세번째", id="b3", base_no="3"),
            bid(source="국방부", title="네번째", id="b4", base_no="4"),
        ]
        text = notify.format_message(rows)
        self.assertEqual(
            text,
            "[입찰공고 모니터] 신규 공고 4건\n"
            "기관: 국방부 2건, 나라장터 2건\n"
            "• 대표 공고명 외 3건",
        )
        self.assertLessEqual(len(text), 200)

    def test_trims_only_when_over_200(self):
        short = [bid(source="NIA", title="짧은 제목")]
        self.assertNotIn("…", notify.format_message(short))

        long_title = "가" * 220
        text = notify.format_message([bid(source="NIA", title=long_title)])
        self.assertLessEqual(len(text), 200)
        self.assertTrue(text.endswith("…") or "…" in text)
        self.assertTrue(text.startswith("[입찰공고 모니터] 신규 공고 1건\n• [NIA] "))

        header = "[입찰공고 모니터] 신규 공고 1건"
        prefix = "• [NIA] "
        # 헤더·줄바꿈·접두를 제외한 나머지를 채워 정확히 200자가 되게 한다.
        fill = 200 - len(header) - 1 - len(prefix)
        exact = notify.format_message([bid(source="NIA", title="나" * fill)])
        self.assertEqual(len(exact), 200)
        self.assertNotIn("…", exact)

        over = notify.format_message([bid(source="NIA", title="나" * (fill + 1))])
        self.assertEqual(len(over), 200)
        self.assertIn("…", over)

    def test_summary_stays_within_200_with_long_names(self):
        rows = [
            bid(source="기관" + "가" * 40, title="대표" + "나" * 180, id=f"x{i}", base_no=str(i))
            for i in range(6)
        ]
        text = notify.format_message(rows)
        self.assertLessEqual(len(text), 200)
        self.assertTrue(text.startswith("[입찰공고 모니터] 신규 공고 6건\n"))
        self.assertIn("외 5건", text)

    def test_template_has_link_and_button(self):
        obj = notify.template_object("안녕")
        self.assertEqual(obj["object_type"], "text")
        self.assertEqual(obj["link"]["web_url"], notify.SITE_URL)
        self.assertEqual(obj["buttons"][0]["title"], "입찰공고 보러가기")
        self.assertEqual(obj["buttons"][0]["link"]["mobile_web_url"], notify.SITE_URL)


class TokenParseTest(unittest.TestCase):
    def test_plural_comma_and_newline(self):
        env = {"KAKAO_REFRESH_TOKENS": "aaa, bbb\nccc", "KAKAO_REFRESH_TOKEN": "zzz"}
        self.assertEqual(notify.parse_refresh_tokens(env), ["aaa", "bbb", "ccc"])

    def test_singular_fallback(self):
        env = {"KAKAO_REFRESH_TOKEN": "only-one"}
        self.assertEqual(notify.parse_refresh_tokens(env), ["only-one"])


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload

    def json(self):
        return self._payload


class KakaoSendTest(unittest.TestCase):
    def test_refresh_then_memo_send(self):
        calls = []

        def post(url, data=None, headers=None, timeout=None):
            calls.append({"url": url, "data": data, "headers": headers})
            if url == notify.TOKEN_URL:
                self.assertEqual(data["grant_type"], "refresh_token")
                self.assertEqual(data["client_id"], "rest-key")
                self.assertEqual(data["refresh_token"], "refresh-1")
                return FakeResponse(200, {"access_token": "access-1", "token_type": "bearer"})
            if url == notify.MEMO_URL:
                self.assertEqual(headers["Authorization"], "Bearer access-1")
                payload = json.loads(data["template_object"])
                self.assertEqual(payload["object_type"], "text")
                self.assertEqual(payload["text"], "본문")
                self.assertEqual(payload["link"]["web_url"], notify.SITE_URL)
                self.assertEqual(payload["buttons"][0]["title"], "입찰공고 보러가기")
                return FakeResponse(200, {"result_code": 0})
            raise AssertionError(url)

        sent = notify.notify_recipients("본문", "rest-key", ["refresh-1"], post=post, log=lambda *_: None)
        self.assertEqual(sent, 1)
        self.assertEqual([c["url"] for c in calls], [notify.TOKEN_URL, notify.MEMO_URL])

    def test_missing_secrets_skip_cleanly(self):
        logs = []
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([bid()], path=path)
            code = notify.main(env={}, post=Mock(side_effect=AssertionError("호출 금지")), pending_path=path, log=logs.append)
        self.assertEqual(code, 0)
        self.assertTrue(any("건너뜁니다" in line for line in logs))

    def test_zero_pending_stays_silent(self):
        logs = []
        post = Mock(side_effect=AssertionError("호출 금지"))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([], path=path)
            code = notify.main(
                env={"KAKAO_REST_API_KEY": "k", "KAKAO_REFRESH_TOKEN": "t"},
                post=post,
                pending_path=path,
                log=logs.append,
            )
        self.assertEqual(code, 0)
        post.assert_not_called()
        self.assertTrue(any("신규 공고 없음" in line for line in logs))

    def test_api_failure_warns_without_secrets_and_returns_zero(self):
        secret_key = "RESTKEYVALUE"
        secret_token = "REFRESHTOKENVALUE"
        logs = []

        def post(url, data=None, headers=None, timeout=None):
            raise RuntimeError(f"boom {secret_key} {secret_token} Bearer accesstoken")

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pending.json")
            notify.write_pending([bid(title="새 공고")], path=path)
            code = notify.main(
                env={"KAKAO_REST_API_KEY": secret_key, "KAKAO_REFRESH_TOKENS": secret_token},
                post=post,
                pending_path=path,
                log=logs.append,
            )
        self.assertEqual(code, 0)
        joined = "\n".join(logs)
        self.assertIn("알림 실패", joined)
        self.assertNotIn(secret_key, joined)
        self.assertNotIn(secret_token, joined)
        self.assertNotIn("accesstoken", joined)

    def test_redact_strips_keys(self):
        env = {"KAKAO_REST_API_KEY": "abcd1234", "KAKAO_REFRESH_TOKEN": "refresh-secret"}
        text = notify.redact("key=abcd1234 token=refresh-secret Authorization Bearer tok_live", env=env)
        self.assertNotIn("abcd1234", text)
        self.assertNotIn("refresh-secret", text)
        self.assertNotIn("tok_live", text)


if __name__ == "__main__":
    unittest.main()
