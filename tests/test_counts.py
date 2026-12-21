"""신규·3일 내 마감 집계가 사전규격을 포함하는지 확인한다."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run


def row(**kw):
    rec = {
        "id": kw.get("id", "bid-1"),
        "prespec": False,
        "구분": "본공고 용역",
        "is_new": False,
        "closing_soon": False,
        "life": "active",
    }
    rec.update(kw)
    return rec


class SummaryCountsTest(unittest.TestCase):
    def test_new_includes_prespec_and_regular_bids(self):
        notices = [
            row(id="bid-new", is_new=True),
            row(id="bid-old", is_new=False),
            row(id="spec-new", prespec=True, 구분="사전규격", is_new=True),
            row(id="spec-old", prespec=True, 구분="사전규격", is_new=False),
        ]
        counts = run.summary_counts(notices)
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["prespec"], 2)
        self.assertEqual(counts["new"], 2)

    def test_new_prespec_only_still_counts(self):
        notices = [
            row(id="bid-old"),
            row(id="spec-new", prespec=True, 구분="사전규격", is_new=True),
        ]
        counts = run.summary_counts(notices)
        self.assertEqual(counts["total"], 1)
        self.assertEqual(counts["prespec"], 1)
        self.assertEqual(counts["new"], 1)

    def test_closing_soon_includes_prespec(self):
        notices = [
            row(id="bid-soon", closing_soon=True),
            row(id="spec-soon", prespec=True, 구분="사전규격", closing_soon=True),
            row(id="bid-later", closing_soon=False),
        ]
        counts = run.summary_counts(notices)
        self.assertEqual(counts["closing_soon"], 2)
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["prespec"], 1)

    def test_empty_list(self):
        counts = run.summary_counts([])
        self.assertEqual(counts, {"total": 0, "prespec": 0, "new": 0, "closing_soon": 0})

    def test_cancelled_new_flag_is_not_counted(self):
        notices = [
            row(id="bid-new", is_new=True),
            row(id="bid-cancel", is_new=True, life="cancelled"),
            row(id="spec-gone", prespec=True, 구분="사전규격", is_new=True, life="removed"),
        ]
        counts = run.summary_counts(notices)
        self.assertEqual(counts["new"], 1)


if __name__ == "__main__":
    unittest.main()
