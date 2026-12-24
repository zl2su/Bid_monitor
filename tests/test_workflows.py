"""워크플로가 카카오톡 시크릿을 넘기지 않고, Google Chat은 국내 수집에서만 한 번 보내는지 확인한다."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MONITOR = ROOT / ".github" / "workflows" / "monitor.yml"
KR_FILL = ROOT / ".github" / "workflows" / "kr-fill.yml"
WORKFLOWS = (MONITOR, KR_FILL)
KAKAO_ENV = ("KAKAO_REST_API_KEY", "KAKAO_REFRESH_TOKEN", "KAKAO_REFRESH_TOKENS")
ACTIVE_ENV = re.compile(r"^\s+([A-Z0-9_]+):\s+")
SCHEDULE_BLOCK = re.compile(r"(?m)^on:\n(?:  .*\n)*?  schedule:")


def notify_step_block(text):
    marker = "- name: 신규 공고 알림"
    start = text.find(marker)
    if start < 0:
        raise AssertionError("신규 공고 알림 단계가 없습니다.")
    rest = text[start:]
    next_step = rest.find("\n      - name:", len(marker))
    return rest if next_step < 0 else rest[:next_step]


def active_env_names(block):
    names = []
    for line in block.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        match = ACTIVE_ENV.match(line)
        if match:
            names.append(match.group(1))
    return names


class WorkflowNotifyEnvTest(unittest.TestCase):
    def test_monitor_does_not_send_google_chat(self):
        text = MONITOR.read_text(encoding="utf-8")
        self.assertNotIn("python notify.py", text)
        self.assertNotIn("notify.py", text)
        self.assertNotIn("- name: 신규 공고 알림", text)
        self.assertIn("data/pending_notify.json", text)
        self.assertIn("kr-fill.yml", text)

    def test_kr_fill_sends_combined_google_chat(self):
        text = KR_FILL.read_text(encoding="utf-8")
        block = notify_step_block(text)
        names = active_env_names(block)
        for name in KAKAO_ENV:
            self.assertNotIn(name, names)
        self.assertIn("notify.py", block)
        self.assertIn("--sync-ref", block)
        self.assertIn("GOOGLE_CHAT_WEBHOOK_URL", names)
        self.assertIn(
            "GOOGLE_CHAT_WEBHOOK_URL: ${{ secrets.GOOGLE_CHAT_WEBHOOK_URL }}",
            block,
        )
        self.assertIn("data/pending_notify.json", text)
        self.assertIn("data/notified.json", text)
        self.assertIn("--reconcile-ref", text)

    def test_kakao_secret_names_remain_commented_for_reenable(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=path.name):
                text = path.read_text(encoding="utf-8")
                for name in KAKAO_ENV:
                    self.assertIn(f"# {name}: ${{{{ secrets.{name} }}}}", text)
                self.assertNotRegex(text, rf"(?m)^\s+{KAKAO_ENV[0]}:")

    def test_schedule_stays_removed_and_window_comment_is_1010(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("schedule:", text)
                self.assertIsNone(SCHEDULE_BLOCK.search(text))
                self.assertIn("workflow_dispatch", text)
                self.assertIn("10:10·17:30", text)
                self.assertNotIn("09:00·17:30", text)

    def test_pending_notify_is_committed_not_ignored(self):
        ignored = {
            line.strip()
            for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        self.assertNotIn("data/pending_notify.json", ignored)
        self.assertNotIn("data/notified.json", ignored)
        self.assertTrue((ROOT / "data" / "pending_notify.json").is_file())
        self.assertTrue((ROOT / "data" / "notified.json").is_file())


if __name__ == "__main__":
    unittest.main()
