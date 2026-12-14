"""두 번 이상 수집한 것처럼 취소·정정·삭제·연결을 확인한다."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import history


def notice(**kw):
    base = {
        "id": kw.get("id", "x"),
        "source": "나라장터",
        "via": "나라장터 API",
        "구분": "본공고 용역",
        "title": "정보시스템 유지관리",
        "url": "https://example.test/bid",
        "agency": "조달청",
        "amount": "1.0억원",
        "deadline": "2026-12-20 10:00",
        "posted": "2026-12-01",
        "notice_no": "R26BK00000001-000",
        "contract": "제한경쟁",
        "limits": ["중소기업"],
        "demand": "한국지능정보사회진흥원",
        "prespec": False,
        "base_no": "R26BK00000001",
        "ord": "000",
        "spec_ref": "",
        "ref_no": "",
        "bid_refs": [],
        "rebid": False,
        "cancel": False,
        "amend": False,
        "track": "api:나라장터",
    }
    base.update(kw)
    return base


class LifecycleTest(unittest.TestCase):
    def test_two_runs_cover_cancel_correction_removal_and_links(self):
        day1 = "2026-12-10"
        day2 = "2026-12-11"
        h = history.empty_history()
        prespec = notice(
            id="spec-1", source="나라장터", title="정보시스템 유지관리", prespec=True,
            구분="사전규격", notice_no="R26BD00000009", base_no="R26BD00000009", ord="",
            url="https://example.test/spec", track="api:사전규격", deadline="2026-12-18 18:00",
        )
        original = notice(id="bid-1", url="https://example.test/bid-1")
        vanishing = notice(
            id="bid-gone", title="클라우드 관제", notice_no="R26BK00000002-000",
            base_no="R26BK00000002", url="https://example.test/gone", demand="국방부",
        )
        h = history.apply_history(h, [prespec, original, vanishing], {"api:나라장터", "api:사전규격"}, day1)

        corrected = notice(
            id="bid-1b", ord="001", notice_no="R26BK00000001-001", deadline="2026-12-19 10:00",
            amount="1.2억원", limits=["중소기업", "지역제한"], url="https://example.test/bid-1",
            spec_ref="R26BD00000009",
        )
        cancelled = notice(
            id="bid-cancel", title="취소된 보안 관제", notice_no="R26BK00000003-000",
            base_no="R26BK00000003", url="https://example.test/cancel", cancel=True, 구분="취소공고 용역",
        )
        # 사라진 공고는 아직 한 번만 빠졌다.
        h = history.apply_history(h, [prespec, corrected, cancelled], {"api:나라장터", "api:사전규격"}, day2)
        shown = {n["id"]: n for n in history.display_notices(h)}
        self.assertEqual(shown["bid-1b"]["life"], "corrected")
        fields = {c["field"]: c for c in shown["bid-1b"]["changes"]}
        self.assertEqual(fields["마감"]["from"][:10], "2026-12-20")
        self.assertEqual(fields["마감"]["to"][:10], "2026-12-19")
        self.assertEqual(fields["마감"]["detected"], day2)
        self.assertIn("금액", fields)
        self.assertIn("참가자격", fields)
        self.assertEqual(shown["bid-cancel"]["life"], "cancelled")
        self.assertEqual(shown["bid-gone"]["life"], "active")
        self.assertEqual(shown["bid-1b"]["spec_url"], "https://example.test/spec")
        self.assertEqual(shown["spec-1"]["bid_url"], "https://example.test/bid-1")

        # 출처가 또 성공했는데 여전히 없으면 원본 삭제됨.
        h = history.apply_history(h, [prespec, corrected, cancelled], {"api:나라장터", "api:사전규격"}, "2026-12-12")
        gone = [n for n in history.display_notices(h) if n["id"] == "bid-gone"][0]
        self.assertEqual(gone["life"], "removed")
        self.assertEqual(gone["removed_on"], "2026-12-12")
        self.assertEqual(gone["url"], "https://example.test/gone")

    def test_failed_source_does_not_count_as_missing(self):
        h = history.empty_history()
        item = notice(id="nia-1", source="NIA", track="site:NIA", via="기관 사이트",
                      notice_no="R26BK00000008-000", base_no="R26BK00000008", url="https://example.test/nia")
        h = history.apply_history(h, [item], {"site:NIA"}, "2026-12-10")
        h = history.apply_history(h, [], set(), "2026-12-11")
        h = history.apply_history(h, [], set(), "2026-12-12")
        self.assertEqual(history.display_notices(h)[0]["life"], "active")

    def test_title_and_demand_link_and_rebid(self):
        h = history.empty_history()
        spec = notice(id="spec-9", prespec=True, 구분="사전규격", title="위성 데이터 플랫폼",
                      notice_no="R26BD9", base_no="R26BD9", demand="국방부", track="api:사전규격",
                      url="https://example.test/spec9")
        bid = notice(id="bid-9", title="위성 데이터 플랫폼", demand="국방부",
                     notice_no="R26BK9-000", base_no="R26BK9", url="https://example.test/bid9")
        again = notice(id="bid-re", 구분="재공고 용역", title="재공고 위성 데이터 플랫폼", rebid=True,
                       ref_no="이전 R26BK9", notice_no="R26BK10-000", base_no="R26BK10",
                       url="https://example.test/re", demand="국방부")
        h = history.apply_history(h, [spec, bid, again], {"api:나라장터", "api:사전규격"}, "2026-12-11")
        shown = {n["id"]: n for n in history.display_notices(h)}
        self.assertEqual(shown["spec-9"]["bid_url"], "https://example.test/bid9")
        self.assertEqual(shown["bid-9"]["spec_url"], "https://example.test/spec9")
        self.assertEqual(shown["bid-re"]["rebid_url"], "https://example.test/bid9")

    def test_closed_notice_is_not_marked_removed(self):
        h = history.empty_history()
        old = notice(id="old", deadline="2026-12-01 10:00", notice_no="R26BK7-000", base_no="R26BK7")
        h = history.apply_history(h, [old], {"api:나라장터"}, "2026-12-01")
        h = history.apply_history(h, [], {"api:나라장터"}, "2026-12-10")
        h = history.apply_history(h, [], {"api:나라장터"}, "2026-12-11")
        self.assertEqual(history.display_notices(h)[0]["life"], "active")


if __name__ == "__main__":
    unittest.main()
