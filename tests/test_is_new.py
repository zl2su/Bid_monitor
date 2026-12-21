"""오늘(KST) 발견한 공고는 하루 동안 신규로 남고, 카카오 알림은 한 번만 간다."""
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


class SameDayNewTest(unittest.TestCase):
    def test_notice_stays_new_after_later_run_same_kst_day(self):
        day = "2026-12-21"
        baseline = notice(id="bid-old")
        spec = notice(
            id="spec-R26BD00318219", title="'27년 통신장비 구매", base_no="R26BD00318219",
            notice_no="R26BD00318219", prespec=True,
        )
        dss = notice(
            id="d2b-DSS0033-1", source="국방전자조달", title="주전산기 국방VDI",
            base_no="DSS0033", notice_no="DSS0033",
        )

        rows, seen, pending = simulate_run([baseline], {"ids": []}, day)
        self.assertFalse(rows[0]["is_new"])
        self.assertEqual(pending, [])

        rows, seen, pending = simulate_run(
            [baseline, spec], seen, day, prev_notices=rows, prev_updated=day + " 17:57",
        )
        by_id = {r["id"]: r for r in rows}
        self.assertTrue(by_id["spec-R26BD00318219"]["is_new"])
        self.assertEqual(by_id["spec-R26BD00318219"]["first_seen"], day)
        self.assertFalse(by_id["bid-old"]["is_new"])
        self.assertEqual([r["id"] for r in pending], ["spec-R26BD00318219"])

        rows, seen, pending = simulate_run(
            [baseline, spec, dss], seen, day, prev_notices=rows, prev_updated=day + " 18:26",
        )
        by_id = {r["id"]: r for r in rows}
        self.assertTrue(by_id["spec-R26BD00318219"]["is_new"], "같은 날 다음 수집에서도 신규가 유지되어야 한다")
        self.assertTrue(by_id["d2b-DSS0033-1"]["is_new"])
        self.assertFalse(by_id["bid-old"]["is_new"])
        self.assertEqual(run.summary_counts(rows)["new"], 2)
        self.assertEqual([r["id"] for r in pending], ["d2b-DSS0033-1"])
        self.assertNotIn("spec-R26BD00318219", [r["id"] for r in pending])

        next_day = "2026-12-22"
        rows, seen, pending = simulate_run(
            [baseline, spec, dss], seen, next_day, prev_notices=rows, prev_updated=day + " 18:26",
        )
        by_id = {r["id"]: r for r in rows}
        self.assertFalse(by_id["spec-R26BD00318219"]["is_new"])
        self.assertFalse(by_id["d2b-DSS0033-1"]["is_new"])
        self.assertEqual(run.summary_counts(rows)["new"], 0)
        self.assertEqual(pending, [])

    def test_first_run_baseline_is_not_flooded_later_same_day(self):
        day = "2026-12-21"
        rows, seen, pending = simulate_run(
            [notice(id="a"), notice(id="b", base_no="B")], {"ids": []}, day,
        )
        self.assertTrue(all(not r["is_new"] for r in rows))
        self.assertEqual(pending, [])
        rows, seen, pending = simulate_run(
            [notice(id="a"), notice(id="b", base_no="B")], seen, day, prev_notices=rows, prev_updated=day,
        )
        self.assertTrue(all(not r["is_new"] for r in rows))
        self.assertEqual(run.summary_counts(rows)["new"], 0)
        self.assertEqual(pending, [])

    def test_cancelled_or_removed_today_is_not_new(self):
        day = "2026-12-21"
        seen = {"ids": ["bid-old"], "baseline_ids": ["bid-old"], "first_seen": {}}
        cancelled = notice(id="bid-cancel", base_no="CAN", life="cancelled")
        removed = notice(id="bid-gone", base_no="GONE", life="removed")
        live = notice(id="bid-live", base_no="LIVE")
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

    def test_migrates_today_discoveries_that_already_lost_is_new(self):
        """이미 저장된 목록에서 is_new 가 꺼졌어도, 오늘 처음 본 공고는 다시 신규가 된다."""
        day = "2026-12-21"
        spec = notice(id="spec-R26BD00318219", prespec=True, base_no="R26BD00318219", is_new=False)
        dss = notice(id="d2b-DSS0033-1", source="국방전자조달", base_no="DSS0033", is_new=True)
        old = notice(id="bid-old")
        seen = {"ids": ["bid-old", "spec-R26BD00318219", "d2b-DSS0033-1"]}
        git_dates = {
            "spec-R26BD00318219": day,
            "d2b-DSS0033-1": day,
        }
        rows, seen_out, pending = simulate_run(
            [old, spec, dss], seen, day,
            prev_notices=[old, spec, dss], prev_updated=day + " 18:26",
            git_dates=git_dates,
        )
        by_id = {r["id"]: r for r in rows}
        self.assertTrue(by_id["spec-R26BD00318219"]["is_new"])
        self.assertTrue(by_id["d2b-DSS0033-1"]["is_new"])
        self.assertFalse(by_id["bid-old"]["is_new"])
        self.assertEqual(pending, [])
        self.assertEqual(seen_out["first_seen"]["spec-R26BD00318219"], day)
        self.assertEqual(seen_out["first_seen"]["d2b-DSS0033-1"], day)

    def test_prev_snapshot_is_new_recovers_without_git(self):
        day = "2026-12-21"
        dss = notice(id="d2b-DSS0033-1", source="국방전자조달", base_no="DSS0033", is_new=True)
        old = notice(id="bid-old")
        seen = {"ids": ["bid-old", "d2b-DSS0033-1"], "baseline_ids": ["bid-old"]}
        rows, _, pending = simulate_run(
            [old, dss], seen, day, prev_notices=[old, dss], prev_updated=day + " 18:26",
        )
        by_id = {r["id"]: r for r in rows}
        self.assertTrue(by_id["d2b-DSS0033-1"]["is_new"])
        self.assertFalse(by_id["bid-old"]["is_new"])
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
