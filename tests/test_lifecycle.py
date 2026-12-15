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

    def test_pages_only_iitp_and_prespec_survive_hosted_failure(self):
        """호스티드 수집이 읽은 git 데이터에 없고, 직전 배포에만 있던 5+5건."""
        previous = []
        for i in range(5):
            previous.append(notice(
                id=f"iitp-{4624+i}", source="IITP", track="site:IITP", via="기관 사이트",
                title=f"IITP 유지 {i}", notice_no=f"IITP{i}-000", base_no=f"IITP{i}",
                url=f"https://example.test/iitp{i}", life="active",
            ))
        for i, src in enumerate(["조달청 서울", "조달청 서울", "조달청 서울", "나라장터", "나라장터"]):
            previous.append(notice(
                id=f"spec-R26BD{i}", source=src, prespec=True, 구분="사전규격",
                title=f"사전규격 {i}", notice_no=f"R26BD{i}", base_no=f"R26BD{i}",
                track="api:사전규격", url=f"https://example.test/spec{i}",
                deadline="2026-12-20 18:00", life="active",
            ))
        h = history.empty_history()
        history.hold_tracks(h, previous, {"site:IITP", "api:사전규격"})
        live = notice(id="bid-live", title="계속 보이는 공고", notice_no="R26BK88-000", base_no="R26BK88")
        for day in ("2026-12-14", "2026-12-15"):
            h = history.apply_history(h, [live], {"api:나라장터", "api:국방전자조달", "site:NIA"}, day)
        shown = history.display_notices(h)
        iitp = [n for n in shown if n["source"] == "IITP"]
        specs = [n for n in shown if n.get("prespec")]
        self.assertEqual(len(iitp), 5)
        self.assertEqual(len(specs), 5)
        self.assertEqual(sum(1 for n in specs if n["source"] == "조달청 서울"), 3)
        self.assertEqual(sum(1 for n in specs if n["source"] == "나라장터"), 2)
        self.assertTrue(all(n["life"] == "active" for n in iitp + specs))

    def test_failed_fetch_does_not_delete_or_cancel_while_others_succeed(self):
        h = history.empty_history()
        iitp = notice(id="iitp-1", source="IITP", track="site:IITP", via="기관 사이트",
                      notice_no="IITP-1-000", base_no="IITP-1", url="https://example.test/iitp",
                      title="해외에서 못 여는 공고")
        spec = notice(id="spec-kr", prespec=True, 구분="사전규격", title="사전규격 유지",
                      notice_no="R26BD77", base_no="R26BD77", track="api:사전규격",
                      url="https://example.test/spec-kr", deadline="2026-12-20 18:00")
        live = notice(id="bid-live", title="계속 보이는 공고", notice_no="R26BK88-000",
                      base_no="R26BK88", url="https://example.test/live")
        h = history.apply_history(h, [iitp, spec, live], {"site:IITP", "api:사전규격", "api:나라장터"}, "2026-12-10")
        # IITP와 사전규격 조회는 실패했다. 성공한 나라장터 목록에 그 공고가 없어도 삭제·취소가 아니다.
        for day in ("2026-12-11", "2026-12-12"):
            h = history.apply_history(h, [live], {"api:나라장터"}, day)
        shown = {n["id"]: n for n in history.display_notices(h)}
        self.assertEqual(shown["iitp-1"]["life"], "active")
        self.assertEqual(shown["spec-kr"]["life"], "active")
        self.assertEqual(shown["bid-live"]["life"], "active")

    def test_hold_tracks_keeps_previous_notices_across_failed_fetches(self):
        h = history.empty_history()
        previous = notice(id="iitp-old", source="IITP", track="site:IITP", via="기관 사이트",
                          notice_no="IITP-9-000", base_no="IITP-9", url="https://example.test/old",
                          title="지난 국내 수집", life="active", last_seen="2026-12-10")
        history.hold_tracks(h, [previous], {"site:IITP"})
        h = history.apply_history(h, [], {"api:나라장터"}, "2026-12-12")
        h = history.apply_history(h, [], {"api:나라장터"}, "2026-12-13")
        kept = history.display_notices(h)[0]
        self.assertEqual(kept["id"], "iitp-old")
        self.assertEqual(kept["life"], "active")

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



class TimeBasedExpiry(unittest.TestCase):
    def test_deadline_time_is_compared(self):
        self.assertFalse(history.still_open("2026-12-15 10:00", "2026-12-15 10:10"))
        self.assertTrue(history.still_open("2026-12-15 10:30", "2026-12-15 10:10"))
        self.assertTrue(history.still_open("2026-12-15", "2026-12-15 23:00"))  # 날짜만 있으면 그날 끝까지
        self.assertFalse(history.still_open("2026-12-14 23:59", "2026-12-15 00:05"))
        self.assertTrue(history.still_open("", "2026-12-15 10:10"))
        self.assertTrue(history.still_open("2026-12-15 10:00", "2026-12-15"))  # 날짜만 넘기면 예전처럼 날짜 비교

    def test_prune_and_display_use_time(self):
        h = {"items": {
            "a": {"latest": {"id": "a", "deadline": "2026-12-15 10:00"}, "status": "active"},
            "b": {"latest": {"id": "b", "deadline": "2026-12-15 10:30"}, "status": "active"},
            "c": {"latest": {"id": "c", "deadline": ""}, "status": "active"},
        }}
        self.assertEqual({n["id"] for n in history.display_notices(h, "2026-12-15 10:10")}, {"b", "c"})
        history.prune_expired(h, "2026-12-15 10:10")
        self.assertEqual(set(h["items"]), {"b", "c"})

if __name__ == "__main__":
    unittest.main()
