"""IRIS(범부처통합연구지원시스템) 목록·상세 파서, ICT 필터, 오류 처리, 중복 제거를 확인한다."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run

FIX = Path(__file__).resolve().parent / "fixtures"


def read(name):
    return (FIX / name).read_text(encoding="utf-8")


def load_json(name):
    return json.loads(read(name))


class IrisParserTest(unittest.TestCase):
    def test_json_list_extracts_ids_agency_period_and_detail_url(self):
        rows, pag = run.parse_iris_ancm_json(load_json("iris_list.json"))
        by_id = {r["ancm_id"]: r for r in rows}
        bio = by_id["025797"]
        self.assertEqual(bio["title"], "2027년도 치매의료기술연구개발사업 1차 신규과제 공모")
        self.assertEqual(bio["agency"], "한국연구재단")
        self.assertEqual(bio["demand"], "과학기술정보통신부")
        self.assertEqual(bio["posted"], "2026-12-24")
        self.assertEqual(bio["deadline"], "2027-01-26")
        self.assertEqual(
            bio["url"],
            "https://www.iris.go.kr/contents/retrieveBsnsAncmView.do?ancmId=025797&ancmPrg=ancmIng",
        )
        self.assertIn("025658", by_id)
        self.assertEqual(pag.get("recordCountPerPage"), 10)
        self.assertGreaterEqual(len(rows), 8)

    def test_upcoming_json_uses_pre_detail_url(self):
        rows, _ = run.parse_iris_ancm_json(load_json("iris_list_pre.json"))
        row = next(r for r in rows if r["ancm_id"] == "025737")
        self.assertEqual(row["status"], "예정")
        self.assertIn("ancmPrg=ancmPre", row["url"])
        self.assertIn("AI 기반 항만 안전관리 플랫폼", row["title"])

    def test_html_list_fallback_reads_ids_and_titles(self):
        rows = {r["ancm_id"]: r for r in run.parse_iris_ancm_html(read("iris_list.html"))}
        row = rows["025797"]
        self.assertIn("치매의료기술", row["title"])
        self.assertEqual(row["agency"], "한국연구재단")
        self.assertEqual(row["demand"], "과학기술정보통신부")
        self.assertEqual(row["posted"], "2026-12-24")
        self.assertGreaterEqual(len(rows), 8)

    def test_detail_reads_ministry_agency_deadline_and_body_only(self):
        info = run.parse_iris_ancm_detail(read("iris_view_ai.html"))
        self.assertIn("AI 기반 임도", info["title"])
        self.assertEqual(info["agency"], "한국임업진흥원")
        self.assertEqual(info["demand"], "산림청")
        self.assertEqual(info["posted"], "2026-12-23")
        self.assertEqual(info["deadline"][:10], "2027-01-22")
        self.assertIn("AI 기반 임도", info["body"])
        self.assertNotIn("개인정보처리방침", info["body"])
        self.assertNotIn("고객센터 정보보호", info["body"])

    def test_nested_notice_body_is_not_cut_at_inner_div(self):
        info = run.parse_iris_ancm_detail(read("iris_view_ax.html"))
        self.assertIn("인공지능", info["body"])
        self.assertIn("17:00", info["deadline"])
        self.assertEqual(info["agency"], "정보통신산업진흥원")

    def test_bio_detail_is_not_ict_from_title_or_body(self):
        info = run.parse_iris_ancm_detail(read("iris_view_bio.html"))
        self.assertFalse(run.ict_match(info["title"]))
        self.assertFalse(run.iris_relevant(info["title"], info["body"]))
        self.assertEqual(info["deadline"], "2027-01-26")

    def test_chrome_keywords_are_not_used_as_body(self):
        html = (
            "<html><body>개인정보처리방침 보안교육 안내문 서비스 모델 구축 정보시스템"
            + read("iris_view_bio.html")
            + "</body></html>"
        )
        info = run.parse_iris_ancm_detail(html)
        self.assertFalse(run.iris_relevant(info["title"], info["body"]))

    def test_bad_json_raises(self):
        with self.assertRaises(RuntimeError):
            run.parse_iris_ancm_json(["not", "an", "object"])
        with self.assertRaises(RuntimeError):
            run.parse_iris_ancm_json({"paginationInfo": {}})
        with self.assertRaises(RuntimeError):
            run.parse_iris_ancm_json({"listBsnsAncmBtinSitu": "nope"})


class IrisFilterTest(unittest.TestCase):
    def test_ai_title_is_kept(self):
        self.assertTrue(run.iris_relevant("AI 기반 임도 설계 및 유지관리 최적화 기술개발"))

    def test_ax_title_needs_body_keyword(self):
        title = "2027년 「AX실증밸리조성(R&D) 」사업 신규지원대상 과제 통합 공고"
        self.assertFalse(run.ict_match(title))
        info = run.parse_iris_ancm_detail(read("iris_view_ax.html"))
        self.assertTrue(run.iris_relevant(title, info["body"]))

    def test_bio_humanities_and_basic_science_are_dropped(self):
        self.assertFalse(run.iris_relevant("2027년도 바이오·의료기술개발 사업 신규과제 제 1차 공모"))
        self.assertFalse(run.iris_relevant("2027년도 인문학 기초연구 신규과제 공모"))
        self.assertFalse(run.iris_relevant("2027년도 기초연구실(혁신형) 신규과제 공모"))
        self.assertFalse(run.iris_relevant(
            "2027년도 치매의료기술연구개발사업 1차 신규과제 공모",
            "과학기술정보통신부 공고 치매의료기술연구개발사업 신규과제 공모",
        ))
        self.assertFalse(run.iris_relevant(
            "2027년도 기초연구실(혁신형) 신규과제 공모",
            "집단연구지원사업은 범부처통합연구지원시스템(IRIS)을 통해 신청합니다. 전산입력 후 제출",
        ))
        self.assertFalse(run.iris_relevant(
            "2027년도 범부처재생의료기술개발사업 신규지원 대상과제 공고",
            "연구개발계획서 작성 과정에서 생성형 AI 도구를 활용한 경우 사용 내역을 기재",
        ))
        self.assertFalse(run.iris_relevant(
            "2027년도 제1차 식품의약품안전처 출연연구개발사업 신규과제 통합 공고",
            "과제는 IRIS로만 신청(시스템 입력 관련 문의). 접수 마감일 14:00까지",
        ))
        self.assertFalse(run.iris_relevant(
            "2027년 CVC대중견중소기업협력(R&D) 2단계 사업 공고",
            "국가과학기술지식정보서비스(NTIS)를 통해 확인. 보안등급을 분류. 전산장애가 발생할 수 있음",
        ))

    def test_defense_title_is_kept(self):
        self.assertTrue(run.iris_relevant("'K-방산기술 기반 스마트 산불 정밀타격 기술개발' 사업 공고"))

    def test_exclude_keywords_and_test_titles_are_dropped(self):
        self.assertFalse(run.iris_relevant("AI 플랫폼 선정 결과"))
        self.assertFalse(run.iris_relevant("test"))
        self.assertFalse(run.iris_relevant("테스트"))


class IrisCollectorTest(unittest.TestCase):
    def setUp(self):
        self._cache = dict(run.DETAIL_CACHE)
        run.DETAIL_CACHE.clear()

    def tearDown(self):
        run.DETAIL_CACHE.clear()
        run.DETAIL_CACHE.update(self._cache)

    def _session(self, pages, details):
        session = Mock()

        def post(url, data=None, headers=None, timeout=None, verify=None):
            prg = (data or {}).get("ancmPrg")
            page = str((data or {}).get("pageIndex") or "1")
            payload = pages.get((prg, page), {"listBsnsAncmBtinSitu": [], "paginationInfo": {"totalPageCount": 1}})
            resp = Mock()
            resp.raise_for_status = Mock()
            resp.json = Mock(return_value=payload)
            return resp

        def get(url, headers=None, timeout=None, verify=None):
            resp = Mock()
            resp.raise_for_status = Mock()
            resp.text = details.get(url, "")
            if not resp.text:
                raise RuntimeError("missing detail " + url)
            return resp

        session.post.side_effect = post
        session.get.side_effect = get
        return session

    def test_collector_reads_open_rows_and_leaves_ict_filter_to_pipeline(self):
        pages = {
            ("ancmIng", "1"): load_json("iris_list.json"),
            ("ancmPre", "1"): load_json("iris_list_pre.json"),
        }
        details = {
            run.iris_view_url("025797", "ancmIng"): read("iris_view_bio.html"),
            run.iris_view_url("025518", "ancmIng"): read("iris_view_ai.html"),
            run.iris_view_url("025157", "ancmIng"): read("iris_view_ax.html"),
        }
        # Other open rows still request details; return a bio-like empty ICT body.
        session = self._session(pages, details)
        original_get = session.get.side_effect
        bio_ids = ("025797", "025757", "025683", "025679", "025617")

        def get(url, headers=None, timeout=None, verify=None):
            if url in details:
                return original_get(url, headers=headers, timeout=timeout, verify=verify)
            resp = Mock()
            resp.raise_for_status = Mock()
            resp.text = read("iris_view_bio.html") if any(i in url for i in bio_ids) else read("iris_view_ai.html")
            return resp

        session.get.side_effect = get
        rows = run.src_iris(session=session, pause=0)
        ids = [r[6] for r in rows]
        self.assertIn("iris-025658", ids)  # 제목에 AI·데이터
        self.assertIn("iris-025797", ids)  # 바이오 행은 목록에 남기고 파이프라인에서 거른다
        self.assertTrue(all(r[0] == "IRIS" for r in rows))
        self.assertTrue(all(r[3].startswith("https://www.iris.go.kr/contents/retrieveBsnsAncmView.do") for r in rows))
        kept_ai = next(r for r in rows if r[6] == "iris-025658")
        self.assertTrue(kept_ai[7]["deadline"])
        self.assertTrue(kept_ai[7].get("body"))
        bio = next(r for r in rows if r[6] == "iris-025797")
        self.assertFalse(run.iris_relevant(bio[2], bio[7].get("body") or ""))
        self.assertTrue(run.iris_relevant(kept_ai[2], kept_ai[7].get("body") or ""))

    def test_list_http_error_raises(self):
        session = Mock()
        session.post.side_effect = RuntimeError("connection reset")
        session.get.return_value = Mock(text="<html></html>", raise_for_status=Mock())
        with self.assertRaises(Exception):
            run.src_iris(session=session, pause=0, view_html="<html></html>")

    def test_html_fallback_when_json_list_fails(self):
        session = Mock()
        session.post.side_effect = RuntimeError("IRIS 목록 응답이 JSON이 아님")

        def get(url, headers=None, timeout=None, verify=None):
            resp = Mock()
            resp.raise_for_status = Mock()
            if "retrieveBsnsAncmView.do" in url:
                if "025518" in url:
                    resp.text = read("iris_view_ai.html")
                elif "025157" in url:
                    resp.text = read("iris_view_ax.html")
                else:
                    resp.text = read("iris_view_bio.html")
            else:
                resp.text = read("iris_list.html")
            return resp

        session.get.side_effect = get
        rows = run.src_iris(session=session, pause=0, view_html=read("iris_list.html"))
        by_id = {r[6]: r for r in rows}
        self.assertIn("iris-025518", by_id)
        self.assertIn("iris-025797", by_id)
        self.assertTrue(run.iris_relevant(by_id["iris-025518"][2], by_id["iris-025518"][7].get("body") or ""))
        self.assertFalse(run.iris_relevant(by_id["iris-025797"][2], by_id["iris-025797"][7].get("body") or ""))


class IrisPipelineTest(unittest.TestCase):
    def test_iris_runs_on_main_workflow_not_kr_only(self):
        self.assertIn("IRIS", run.SITE)
        self.assertIs(run.SITE["IRIS"], run.src_iris)
        self.assertIn("IRIS", run.ORDER)
        self.assertNotIn("IRIS", run.KR_BOARDS)
        self.assertNotIn("IRIS", run.kr_refresh if hasattr(run, "kr_refresh") else ())

    def test_wanted_path_uses_body_filter_and_open_deadline(self):
        info = run.parse_iris_ancm_detail(read("iris_view_ax.html"))
        row = (
            "IRIS", "기관 사이트", info["title"], run.iris_view_url("025157"),
            info["agency"], info["posted"], "iris-025157",
            {"deadline": info["deadline"], "body": info["body"], "amount": "", "notice_no": info["notice_no"],
             "contract": "", "limits": [], "demand": info["demand"]},
        )
        self.assertTrue(run.iris_relevant(row[2], row[7]["body"]))
        bio = run.parse_iris_ancm_detail(read("iris_view_bio.html"))
        self.assertFalse(run.iris_relevant(bio["title"], bio["body"]))

    def test_same_title_from_iitp_drops_iris_row(self):
        iitp = {"id": "iitp-iris-PBD1", "source": "IITP", "title": "AI 바우처 지원사업 공고"}
        iris = {"id": "iris-025001", "source": "IRIS", "title": "AI 바우처 지원사업 공고"}
        nia = {"id": "nia-1", "source": "NIA", "title": "클라우드 전환"}
        kept = run.drop_iris_overlap([iris, iitp, nia])
        self.assertEqual({r["id"] for r in kept}, {"iitp-iris-PBD1", "nia-1"})

    def test_iris_row_stays_when_no_other_source_has_the_title(self):
        iris = {"id": "iris-025658", "source": "IRIS", "title": "AI 기반 바이오 데이터 소재 통합 분석 활용 지원사업"}
        self.assertEqual(run.drop_iris_overlap([iris]), [iris])

    def test_previous_iitp_title_also_hides_later_iris_copy(self):
        prev = [{"id": "iitp-1", "source": "IITP", "title": "AI 바우처 지원사업 공고"}]
        current = [{"id": "iris-025001", "source": "IRIS", "title": "AI 바우처 지원사업 공고"}]
        self.assertEqual(run.drop_iris_overlap(current, prev), [])

    def test_history_track_for_iris(self):
        import history
        self.assertEqual(history.notice_track({"source": "IRIS"}), "site:IRIS")
        self.assertEqual(history.notice_track({"source": "IRIS", "track": "site:IRIS"}), "site:IRIS")


if __name__ == "__main__":
    unittest.main()
