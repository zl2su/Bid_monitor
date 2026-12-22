"""게시일(KST) 기준 신규 표시와, 카카오 알림은 화면 신규이면서 새로 발견한 공고만 한 번 가는지 확인한다."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import notify
import run


def notice(**kw):
    rec = {
        "id": kw.get("id", "bid-old"),
        "source": "나라장터",
        "title": "기존 공고",
        "base_no": kw.get("base_no", "OLD"),
        "notice_no": "OLD-000",
        "prespec": False,
        "life": "active",
        "posted": "2026-12-16",
        "is_new": False,
    }
    rec.update(kw)
    return rec


def simulate_run(keep, seen, today, prev_notices=None, prev_updated="", git_dates=None):
    """수집 한 번의 신규 표시와 카카오 대기 목록을 재현한다."""
    rows = [dict(r) for r in keep]
    seen_ids = {str(x) for x in (seen.get("ids") or []) if x}
    first_run = not seen_ids
    baseline_ids = {str(x) for x in (seen.get("baseline_ids") or []) if x}
    first_seen = run.load_first_seen_map(seen)
    first_seen = run.remember_first_seen(
        first_seen, rows, seen_ids, today, first_run=first_run, baseline_ids=baseline_ids,
        prev_notices=prev_notices or [], prev_updated=prev_updated, git_dates=git_dates or {},
    )
    run.apply_is_new(rows, first_seen, today, first_run=first_run, baseline_ids=baseline_ids)
    pending = notify.detect_new_bids(rows, seen_ids, prev_notices or [], first_run)
    ids = sorted(seen_ids | {r["id"] for r in rows})
    seen_out = {
        "ids": ids,
        "first_seen": dict(first_seen),
        "baseline_ids": ids if first_run else sorted(baseline_ids),
        "updated": today,
    }
    return rows, seen_out, pending


class PostedDayTest(unittest.TestCase):
    def test_parses_common_posted_formats(self):
        self.assertEqual(run.posted_day("2026-12-21"), "2026-12-21")
        self.assertEqual(run.posted_day("2026-12-21 14:41"), "2026-12-21")
        self.assertEqual(run.posted_day("2026.12.21"), "2026-12-21")
        self.assertEqual(run.posted_day("2026.12.21 14:41"), "2026-12-21")
        self.assertEqual(run.posted_day(""), "")
        self.assertEqual(run.posted_day(None), "")
        self.assertEqual(run.posted_day("게시일 없음"), "")


class PostedDateNewTest(unittest.TestCase):
    def test_posted_today_is_new_even_if_seen_before(self):
        day = "2026-12-21"
        live = notice(id="bid-today", base_no="TODAY", posted="2026-12-21 09:00", first_seen="2026-12-20")
        seen = {
            "ids": ["bid-today"],
            "baseline_ids": ["bid-today"],
            "first_seen": {"bid-today": "2026-12-20"},
        }
        rows, _, pending = simulate_run([live], seen, day, prev_notices=[live], prev_updated=day)
        self.assertTrue(rows[0]["is_new"])
        self.assertEqual(pending, [])
        self.assertEqual(run.summary_counts(rows)["new"], 1)

    def test_older_posted_date_is_not_new_even_if_first_seen_today(self):
        day = "2026-12-21"
        delayed = notice(
            id="spec-R26BD00316591", title="한국국제협력단 전산기기",
            base_no="R26BD00316591", prespec=True, posted="2026-12-16 10:16",
        )
        old = notice(id="bid-old", posted="2026-12-15")
        seen = {"ids": ["bid-old"], "baseline_ids": ["bid-old"], "first_seen": {"bid-old": "2026-12-15"}}
        rows, seen_out, pending = simulate_run(
            [old, delayed], seen, day, prev_notices=[old], prev_updated=day,
        )
        by_id = {r["id"]: r for r in rows}
        self.assertFalse(by_id["spec-R26BD00316591"]["is_new"])
        self.assertEqual(by_id["spec-R26BD00316591"]["first_seen"], day)
        self.assertFalse(by_id["bid-old"]["is_new"])
        self.assertEqual(run.summary_counts(rows)["new"], 0)
        self.assertEqual(pending, [])
        self.assertEqual(seen_out["first_seen"]["spec-R26BD00316591"], day)

    def test_today_posted_notices_match_named_examples(self):
        day = "2026-12-21"
        rows_in = [
            notice(id="spec-old", prespec=True, posted="2026-12-16 10:16", title="12-16 사전규격"),
            notice(
                id="spec-R26BD00318219", prespec=True, base_no="R26BD00318219",
                posted="2026-12-21 14:41", title="'27년 통신장비 구매",
            ),
            notice(
                id="d2b-DSS0033-1", source="국방전자조달", base_no="DSS0033",
                posted="2026-12-21", title="주전산기 국방VDI 가상화, 출입통제체계 통합리스",
            ),
            notice(
                id="d2b-SCI0044-1", source="국방전자조달", base_no="SCI0044",
                posted="2026-12-21", title="AIP수소 구매",
            ),
            notice(id="bid-old", posted="2026-12-16", title="12-16 본공고"),
        ]
        seen = {"ids": [r["id"] for r in rows_in], "first_seen": {r["id"]: day for r in rows_in}}
        rows, _, pending = simulate_run(rows_in, seen, day, prev_notices=rows_in, prev_updated=day)
        new_titles = sorted(r["title"] for r in rows if r["is_new"])
        self.assertEqual(
            new_titles,
            ["'27년 통신장비 구매", "AIP수소 구매", "주전산기 국방VDI 가상화, 출입통제체계 통합리스"],
        )
        self.assertEqual(run.summary_counts(rows)["new"], 3)
        self.assertEqual(pending, [])

    def test_missing_posted_falls_back_to_first_seen(self):
        day = "2026-12-21"
        missing = notice(id="bid-missing", base_no="MISS", posted="")
        unreadable = notice(id="bid-bad", base_no="BAD", posted="날짜미상")
        old_missing = notice(id="bid-old-miss", base_no="OLDM", posted="", first_seen="2026-12-20")
        seen = {
            "ids": ["bid-old-miss"],
            "baseline_ids": ["bid-old-miss"],
            "first_seen": {"bid-old-miss": "2026-12-20"},
        }
        rows, _, pending = simulate_run(
            [missing, unreadable, old_missing], seen, day,
            prev_notices=[old_missing], prev_updated=day,
        )
        by_id = {r["id"]: r for r in rows}
        self.assertTrue(by_id["bid-missing"]["is_new"])
        self.assertTrue(by_id["bid-bad"]["is_new"])
        self.assertFalse(by_id["bid-old-miss"]["is_new"])
        self.assertEqual(sorted(r["id"] for r in pending), ["bid-bad", "bid-missing"])

    def test_missing_posted_fallback_is_silent_on_first_run(self):
        day = "2026-12-21"
        rows, seen, pending = simulate_run(
            [notice(id="a", posted=""), notice(id="b", base_no="B", posted="")],
            {"ids": []}, day,
        )
        self.assertTrue(all(not r["is_new"] for r in rows))
        self.assertEqual(pending, [])
        rows, seen, pending = simulate_run(
            [notice(id="a", posted=""), notice(id="b", base_no="B", posted="")],
            seen, day, prev_notices=rows, prev_updated=day,
        )
        self.assertTrue(all(not r["is_new"] for r in rows))
        self.assertEqual(run.summary_counts(rows)["new"], 0)
        self.assertEqual(pending, [])

    def test_first_run_still_marks_posted_today(self):
        day = "2026-12-21"
        rows, _, pending = simulate_run(
            [
                notice(id="today", base_no="T", posted="2026.12.21"),
                notice(id="old", base_no="O", posted="2026-12-16"),
            ],
            {"ids": []}, day,
        )
        by_id = {r["id"]: r for r in rows}
        self.assertTrue(by_id["today"]["is_new"])
        self.assertFalse(by_id["old"]["is_new"])
        self.assertEqual(pending, [])

    def test_cancelled_or_removed_today_is_not_new(self):
        day = "2026-12-21"
        seen = {"ids": ["bid-old"], "baseline_ids": ["bid-old"], "first_seen": {}}
        cancelled = notice(id="bid-cancel", base_no="CAN", life="cancelled", posted=day)
        removed = notice(id="bid-gone", base_no="GONE", life="removed", posted=day)
        live = notice(id="bid-live", base_no="LIVE", posted=day)
        rows, seen, pending = simulate_run(
            [notice(id="bid-old"), cancelled, removed, live], seen, day,
            prev_notices=[notice(id="bid-old")], prev_updated=day,
        )
        by_id = {r["id"]: r for r in rows}
        self.assertFalse(by_id["bid-cancel"]["is_new"])
        self.assertFalse(by_id["bid-gone"]["is_new"])
        self.assertTrue(by_id["bid-live"]["is_new"])
        self.assertEqual(run.summary_counts(rows)["new"], 1)
        self.assertEqual([r["id"] for r in pending], ["bid-live"])

    def test_kakao_skips_newly_discovered_older_posted_notice(self):
        day = "2026-12-21"
        baseline = notice(id="bid-old", posted="2026-12-15")
        delayed = notice(
            id="spec-R26BD00318219", title="'27년 통신장비 구매", base_no="R26BD00318219",
            notice_no="R26BD00318219", prespec=True, posted="2026-12-16 14:41",
        )
        later = notice(
            id="d2b-DSS0033-1", source="국방전자조달", title="주전산기 국방VDI",
            base_no="DSS0033", notice_no="DSS0033", posted="2026-12-18",
        )
        today_posted = notice(
            id="nia-today", source="NIA", title="오늘 클라우드 전환",
            base_no="NIA-TODAY", notice_no="NIA-TODAY", posted="2026-12-21 09:10",
        )

        rows, seen, pending = simulate_run([baseline], {"ids": []}, day)
        self.assertEqual(pending, [])

        rows, seen, pending = simulate_run(
            [baseline, delayed], seen, day, prev_notices=rows, prev_updated=day + " 17:57",
        )
        by_id = {r["id"]: r for r in rows}
        self.assertFalse(by_id["spec-R26BD00318219"]["is_new"])
        self.assertEqual(pending, [])

        rows, seen, pending = simulate_run(
            [baseline, delayed, later, today_posted], seen, day,
            prev_notices=rows, prev_updated=day + " 18:26",
        )
        by_id = {r["id"]: r for r in rows}
        self.assertFalse(by_id["spec-R26BD00318219"]["is_new"])
        self.assertFalse(by_id["d2b-DSS0033-1"]["is_new"])
        self.assertTrue(by_id["nia-today"]["is_new"])
        self.assertEqual([r["id"] for r in pending], ["nia-today"])

        rows, seen, pending = simulate_run(
            [baseline, delayed, later, today_posted], seen, day,
            prev_notices=rows, prev_updated=day + " 18:40",
        )
        by_id = {r["id"]: r for r in rows}
        self.assertTrue(by_id["nia-today"]["is_new"])
        self.assertEqual(pending, [])

    def test_posted_today_stays_new_on_later_run_same_day(self):
        day = "2026-12-21"
        baseline = notice(id="bid-old", posted="2026-12-15")
        spec = notice(
            id="spec-R26BD00318219", title="'27년 통신장비 구매", base_no="R26BD00318219",
            notice_no="R26BD00318219", prespec=True, posted="2026-12-21 14:41",
        )
        rows, seen, pending = simulate_run([baseline], {"ids": []}, day)
        rows, seen, pending = simulate_run(
            [baseline, spec], seen, day, prev_notices=rows, prev_updated=day + " 17:57",
        )
        self.assertTrue(rows[1]["is_new"])
        self.assertEqual([r["id"] for r in pending], ["spec-R26BD00318219"])
        rows, seen, pending = simulate_run(
            [baseline, spec], seen, day, prev_notices=rows, prev_updated=day + " 18:26",
        )
        by_id = {r["id"]: r for r in rows}
        self.assertTrue(by_id["spec-R26BD00318219"]["is_new"])
        self.assertEqual(pending, [])
        rows, seen, pending = simulate_run(
            [baseline, spec], seen, "2026-12-22", prev_notices=rows, prev_updated=day + " 18:26",
        )
        self.assertFalse({r["id"]: r for r in rows}["spec-R26BD00318219"]["is_new"])
        self.assertEqual(pending, [])


class GitFirstSeenTest(unittest.TestCase):
    def test_repo_history_marks_named_notices_as_discovered_today(self):
        dates = run.git_first_seen_dates()
        if not dates:
            self.skipTest("seen.json git 이력이 없습니다.")
        self.assertEqual(dates.get("spec-R26BD00318219"), "2026-12-21")
        self.assertEqual(dates.get("d2b-DSS0033-1"), "2026-12-21")
        baseline = run.git_baseline_ids()
        self.assertNotIn("spec-R26BD00318219", baseline)
        self.assertNotIn("d2b-DSS0033-1", baseline)
        self.assertTrue(baseline)


if __name__ == "__main__":
    unittest.main()
