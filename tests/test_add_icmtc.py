"""ADD 공모안내와 민군협력진흥원 공지 파서, 본문 키워드, 중복 제거를 확인한다."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run

FIX = Path(__file__).resolve().parent / "fixtures"


def read(name):
    return (FIX / name).read_text(encoding="utf-8")


class AddParserTest(unittest.TestCase):
    def test_list_extracts_notice_ids_dates_and_detail_urls(self):
        rows = {r["notice_no"]: r for r in run.parse_add_list(read("add_list.html"))}
        row = rows["260105"]
        self.assertEqual(row["title_id"], "1783")
        self.assertEqual(row["posted"], "2026-12-22")
        self.assertEqual(row["deadline"], "2027-01-28")
        self.assertIn("민·군겸용기술개발사업", row["title"])
        self.assertEqual(
            row["url"],
            "https://www.add.re.kr/kps/publicNtis/ntisView?noticeId=260105&titleId=1783&menuId=MENU02201",
        )
        self.assertIn("260103", rows)
        self.assertEqual(len(rows), 10)

    def test_detail_reads_agency_deadline_time_and_body_projects(self):
        info = run.parse_add_detail(read("add_view_260105.html"))
        self.assertEqual(info["notice_no"], "260105")
        self.assertEqual(info["agency"], "국방과학연구소")
        self.assertEqual(info["demand"], "방위사업청")
        self.assertEqual(info["posted"], "2026-12-22")
        self.assertEqual(info["deadline"], "2027-01-28 12:00")
        self.assertIn("대대급 엣지클라우드 기반 통합 COP 전술 지휘통제 플랫폼 기술 개발", info["body"])
        self.assertIn("고도자율 AI 기반 다목적 수송용 군집드론 시스템 개발", info["body"])

    def test_umbrella_title_matches_ict_keywords_in_body_only(self):
        info = run.parse_add_detail(read("add_view_260105.html"))
        self.assertFalse(run.ict_match(info["title"]))
        self.assertTrue(run.ict_notice(info["title"], info["body"]))

    def test_materials_notice_is_not_ict_from_title_or_body(self):
        info = run.parse_add_detail(read("add_view_260103.html"))
        self.assertFalse(run.ict_match(info["title"]))
        self.assertFalse(run.ict_notice(info["title"], info["body"]))
        self.assertEqual(info["deadline"], "2027-01-25 16:00")

    def test_full_page_chrome_is_not_used_as_body(self):
        html = (
            "<html><body>개인정보처리방침 보안교육 안내문 서비스 모델 구축"
            + read("add_view_260103.html")
            + "</body></html>"
        )
        info = run.parse_add_detail(html)
        self.assertFalse(run.ict_notice(info["title"], info["body"]))


class IcmtcParserTest(unittest.TestCase):
    def test_list_extracts_link_ids_titles_and_posted_dates(self):
        rows = {r["link_id"]: r for r in run.parse_icmtc_list(read("icmtc_list.html"))}
        row = rows["1205"]
        self.assertIn("민·군겸용기술개발사업", row["title"])
        self.assertEqual(row["posted"], "2026-12-22")
        self.assertEqual(row["url"], "https://www.icmtc.re.kr/board/view?linkId=1205&menuId=MENU00333")
        self.assertEqual(len(rows), 4)

    def test_detail_reads_posted_deadline_and_subprojects(self):
        info = run.parse_icmtc_detail(read("icmtc_view_1205.html"))
        self.assertEqual(info["posted"], "2026-12-22")
        self.assertEqual(info["deadline"], "2027-01-28 12:00")
        self.assertEqual(info["agency"], "민군협력진흥원")
        self.assertIn("지휘통제 플랫폼", info["body"])
        self.assertFalse(run.ict_match(info["title"]))
        self.assertTrue(run.ict_notice(info["title"], info["body"]))

    def test_event_notice_without_ict_keywords_is_dropped(self):
        info = run.parse_icmtc_detail(read("icmtc_view_1203.html"))
        self.assertFalse(run.ict_notice(info["title"], info["body"]))


class DualSourceDedupTest(unittest.TestCase):
    def test_same_program_from_add_and_icmtc_keeps_add(self):
        add = {
            "id": "add-260105", "source": "ADD",
            "title": "2027년 착수 민·군겸용기술개발사업 주관연구개발기관 선정을 위한 연구개발계획서 공모",
            "deadline": "2027-01-28 12:00", "amount": "미기재",
        }
        icmtc = {
            "id": "icmtc-1205", "source": "ICMTC",
            "title": "[공모] 2027년 착수 민·군겸용기술개발사업 주관연구개발기관 선정을 위한 연구개발계획서 공모",
            "deadline": "", "amount": "미기재",
        }
        other = {"id": "nia-1", "source": "NIA", "title": "클라우드 전환", "deadline": "", "amount": ""}
        merged = run.merge_dual_records([icmtc, add, other])
        ids = {r["id"] for r in merged}
        self.assertEqual(ids, {"add-260105", "nia-1"})
        kept = [r for r in merged if r["id"] == "add-260105"][0]
        self.assertEqual(kept["deadline"], "2027-01-28 12:00")

    def test_icmtc_is_skipped_when_add_already_has_the_same_call(self):
        prev = [{
            "id": "add-260105", "source": "ADD",
            "title": "2027년 착수 민·군겸용기술개발사업 주관연구개발기관 선정을 위한 연구개발계획서 공모",
        }]
        current = [{
            "id": "icmtc-1205", "source": "ICMTC",
            "title": "2027년 착수 민·군겸용기술개발사업 주관연구개발기관 선정을 위한 연구개발계획서 공모",
        }]
        self.assertEqual(run.merge_dual_records(current, prev), [])

    def test_display_hides_icmtc_when_add_row_exists(self):
        rows = [
            {"id": "add-260105", "source": "ADD", "title": "2027년 착수 민·군겸용기술개발사업 공모"},
            {"id": "icmtc-1205", "source": "ICMTC", "title": "2027년 착수 민·군겸용기술개발사업 공모"},
        ]
        shown = run.drop_dual_display(rows)
        self.assertEqual([r["id"] for r in shown], ["add-260105"])


if __name__ == "__main__":
    unittest.main()
