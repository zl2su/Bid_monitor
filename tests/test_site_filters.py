"""화면의 게시 중·신규·사전규격 필터가 사전규격을 포함하는지 확인한다."""
import json
import shutil
import subprocess
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
CHROME = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")


def notice(**kw):
    rec = {
        "id": kw.get("id", "bid-1"),
        "source": "나라장터",
        "구분": "본공고 용역",
        "title": "정보시스템 유지관리",
        "url": "https://example.test/bid",
        "agency": "조달청",
        "amount": "1.0억원",
        "deadline": "2026-12-28 10:00",
        "posted": "2026-12-20",
        "notice_no": "R26BK1-000",
        "contract": "제한경쟁",
        "limits": ["중소기업"],
        "demand": "국방부",
        "prespec": False,
        "life": "active",
        "is_new": False,
        "closing_soon": False,
        "changes": [],
    }
    rec.update(kw)
    return rec


FIXTURE = {
    "updated": "2026-12-21 17:57",
    "updated_tz": "KST",
    "first_run": False,
    "total": 2,
    "prespec": 2,
    "new": 2,
    "closing_soon": 2,
    "sources": [{"source": "나라장터", "status": "ok", "count": 2, "prespec": 2, "note": ""}],
    "notices": [
        notice(id="bid-live", title="본공고 유지관리", is_new=False, posted="2026-12-18"),
        notice(
            id="bid-new", title="본공고 신규 보안", is_new=True, posted="2026-12-21",
            closing_soon=True, deadline="2026-12-23 10:00",
        ),
        notice(
            id="spec-live", title="사전규격 기존", prespec=True, 구분="사전규격",
            posted="2026-12-16 10:16", deadline="2026-12-26 18:00", notice_no="R26BD1",
        ),
        notice(
            id="spec-new", title="사전규격 신규 통신장비", prespec=True, 구분="사전규격",
            is_new=True, posted="2026-12-21 14:41", deadline="2026-12-24 00:00",
            notice_no="R26BD2", closing_soon=True,
        ),
    ],
}


PAGE_SCRIPT = r"""
(() => {
  const chips = [...document.querySelectorAll('#stats .chip')].map((chip) => ({
    label: chip.querySelector('span')?.textContent || '',
    count: chip.querySelector('b')?.textContent || '',
    on: chip.classList.contains('on'),
  }));
  const rows = [...document.querySelectorAll('#notice-body tr.item')].map((tr) => ({
    title: tr.querySelector('.name')?.textContent || '',
    kind: tr.querySelector('.kind')?.textContent || '',
    isNew: !!tr.querySelector('.badge-new'),
    posted: tr.querySelector('td.posted')?.innerText.replace(/\s+/g, ' ').trim() || '',
    due: tr.querySelector('td.due')?.innerText.replace(/\s+/g, ' ').trim() || '',
  }));
  return { chips, rows, shown: document.getElementById('shown')?.textContent || '' };
})()
"""


OVERFLOW_SCRIPT = r"""
(() => {
  const table = document.getElementById('notices');
  const issues = [];
  [...table.querySelectorAll('tbody tr.item')].forEach((tr, index) => {
    ['td.posted', 'td.due'].forEach((sel) => {
      const cell = tr.querySelector(sel);
      if (!cell || getComputedStyle(cell).display === 'none') return;
      const box = cell.getBoundingClientRect();
      const range = document.createRange();
      range.selectNodeContents(cell);
      const text = range.getBoundingClientRect();
      if (text.width > box.width + 1 || text.right > box.right + 1 || text.left < box.left - 1) {
        issues.push({
          index, sel, text: cell.innerText.replace(/\s+/g, ' ').trim(),
          cell: [box.left, box.right, box.width],
          textBox: [text.left, text.right, text.width],
        });
      }
    });
  });
  const mobileDates = [...document.querySelectorAll('.card-grid .date-line')].map((line) => {
    const box = line.getBoundingClientRect();
    return { text: line.innerText.replace(/\s+/g, ' ').trim(), height: box.height, width: box.width };
  });
  return { issues, mobileDates, tableWidth: table.getBoundingClientRect().width };
})()
"""


def click_script(label):
    return f"""
(() => {{
  const target = [...document.querySelectorAll('#stats .chip')].find((chip) => (chip.querySelector('span')?.textContent || '') === {json.dumps(label)});
  if (!target) throw new Error('chip missing: ' + {json.dumps(label)});
  target.click();
  return true;
}})()
"""


@unittest.skipUnless(CHROME, "Chrome이 없어 화면 필터 시험을 건너뜁니다.")
class SiteFilterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import websocket  # noqa: F401
        except ImportError as exc:
            raise unittest.SkipTest("websocket-client가 없습니다.") from exc
        cls.tmp = tempfile.TemporaryDirectory()
        cls.site = Path(cls.tmp.name)
        for name in ("index.html", "app.js", "style.css"):
            shutil.copy(SITE / name, cls.site / name)
        (cls.site / "data.json").write_text(json.dumps(FIXTURE, ensure_ascii=False), encoding="utf-8")
        cls.httpd = subprocess.Popen(
            ["python3", "-m", "http.server", "8765", "--directory", str(cls.site)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.profile = tempfile.TemporaryDirectory()
        cls.chrome = subprocess.Popen(
            [
                CHROME, "--headless=new", "--disable-gpu", "--no-sandbox",
                "--remote-debugging-port=9333", f"--user-data-dir={cls.profile.name}",
                "--window-size=1280,900", "about:blank",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls._wait_http("http://127.0.0.1:8765/data.json")
        cls._wait_http("http://127.0.0.1:9333/json/version")

    @classmethod
    def tearDownClass(cls):
        cls.chrome.terminate()
        cls.httpd.terminate()
        cls.chrome.wait(timeout=5)
        cls.httpd.wait(timeout=5)
        cls.profile.cleanup()
        cls.tmp.cleanup()

    @classmethod
    def _wait_http(cls, url, timeout=10):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=1) as res:
                    if res.status == 200:
                        return
            except Exception as exc:
                last = exc
                time.sleep(0.1)
        raise RuntimeError(f"{url} 대기 실패: {last}")

    def _debugger_url(self):
        with urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=2) as res:
            tabs = json.loads(res.read().decode())
        page = next(tab for tab in tabs if tab.get("type") == "page")
        return page["webSocketDebuggerUrl"]

    def open_page(self, width=1280, height=900):
        import websocket
        ws = websocket.create_connection(self._debugger_url(), timeout=10)
        session = CdpSession(ws)
        session.send("Page.enable")
        session.send("Runtime.enable")
        session.send(
            "Emulation.setDeviceMetricsOverride",
            width=width, height=height, deviceScaleFactor=1, mobile=width < 768,
        )
        session.send("Page.navigate", url="http://127.0.0.1:8765/")
        deadline = time.time() + 8
        ready = False
        while time.time() < deadline:
            value = session.evaluate("document.querySelectorAll('#stats .chip').length")
            if value:
                ready = True
                break
            time.sleep(0.1)
        self.assertTrue(ready, "칩이 그려지지 않았습니다.")
        return session

    def chip_count(self, state, label):
        return next(item["count"] for item in state["chips"] if item["label"] == label)

    def test_default_live_list_includes_active_prespec(self):
        session = self.open_page()
        try:
            state = session.evaluate(PAGE_SCRIPT)
            self.assertEqual(self.chip_count(state, "게시 중"), "4")
            self.assertEqual(self.chip_count(state, "사전규격"), "2")
            self.assertEqual(self.chip_count(state, "신규"), "2")
            titles = [row["title"] for row in state["rows"]]
            self.assertIn("본공고 유지관리", titles)
            self.assertIn("사전규격 기존", titles)
            self.assertIn("사전규격 신규 통신장비", titles)
            kinds = {row["title"]: row["kind"] for row in state["rows"]}
            self.assertEqual(kinds["사전규격 신규 통신장비"], "사전규격")
            self.assertEqual(kinds["본공고 유지관리"], "본공고")
        finally:
            session.close()

    def test_new_chip_shows_new_prespec_and_new_bid(self):
        session = self.open_page()
        try:
            session.evaluate(click_script("신규"))
            state = session.evaluate(PAGE_SCRIPT)
            titles = [row["title"] for row in state["rows"]]
            self.assertEqual(sorted(titles), ["본공고 신규 보안", "사전규격 신규 통신장비"])
            self.assertTrue(all(row["isNew"] for row in state["rows"]))
        finally:
            session.close()

    def test_prespec_chip_shows_only_prespec(self):
        session = self.open_page()
        try:
            session.evaluate(click_script("사전규격"))
            state = session.evaluate(PAGE_SCRIPT)
            titles = [row["title"] for row in state["rows"]]
            self.assertEqual(sorted(titles), ["사전규격 기존", "사전규격 신규 통신장비"])
            self.assertTrue(all(row["kind"] == "사전규격" for row in state["rows"]))
        finally:
            session.close()

    def test_soon_chip_includes_prespec(self):
        session = self.open_page()
        try:
            session.evaluate(click_script("3일 내 마감"))
            state = session.evaluate(PAGE_SCRIPT)
            titles = [row["title"] for row in state["rows"]]
            self.assertIn("본공고 신규 보안", titles)
            self.assertIn("사전규격 신규 통신장비", titles)
            self.assertNotIn("본공고 유지관리", titles)
            self.assertEqual(self.chip_count(state, "3일 내 마감"), "2")
        finally:
            session.close()

    def test_desktop_dates_stay_inside_cells(self):
        session = self.open_page(width=1280)
        try:
            result = session.evaluate(OVERFLOW_SCRIPT)
            self.assertEqual(result["issues"], [])
        finally:
            session.close()

    def test_mobile_dates_stay_on_one_line(self):
        session = self.open_page(width=390, height=844)
        try:
            result = session.evaluate(OVERFLOW_SCRIPT)
            self.assertTrue(result["mobileDates"])
            for line in result["mobileDates"]:
                self.assertLessEqual(line["height"], 28, line)
        finally:
            session.close()


class CdpSession:
    def __init__(self, ws):
        self.ws = ws
        self.msg_id = 0

    def send(self, method, **params):
        self.msg_id += 1
        self.ws.send(json.dumps({"id": self.msg_id, "method": method, "params": params}))
        while True:
            payload = json.loads(self.ws.recv())
            if payload.get("id") == self.msg_id:
                if "error" in payload:
                    raise RuntimeError(payload["error"])
                return payload.get("result") or {}

    def evaluate(self, expression):
        result = self.send("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if result.get("exceptionDetails"):
            raise RuntimeError(result["exceptionDetails"])
        return (result.get("result") or {}).get("value")

    def close(self):
        self.ws.close()


if __name__ == "__main__":
    unittest.main()
