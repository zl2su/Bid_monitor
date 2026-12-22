"""워크플로가 카카오톡 시크릿을 notify.py에 넘기지 않고 Google Chat은 유지하는지 확인한다."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = (
    ROOT / ".github" / "workflows" / "monitor.yml",
    ROOT / ".github" / "workflows" / "kr-fill.yml",
)
KAKAO_ENV = ("KAKAO_REST_API_KEY", "KAKAO_REFRESH_TOKEN", "KAKAO_REFRESH_TOKENS")
ACTIVE_ENV = re.compile(r"^\s+([A-Z0-9_]+):\s+")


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
    def test_kakao_secrets_are_not_passed_to_notify(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=path.name):
                text = path.read_text(encoding="utf-8")
                block = notify_step_block(text)
                names = active_env_names(block)
                for name in KAKAO_ENV:
                    self.assertNotIn(name, names)
                self.assertIn("notify.py", block)

    def test_google_chat_webhook_is_still_passed(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=path.name):
                text = path.read_text(encoding="utf-8")
                block = notify_step_block(text)
                names = active_env_names(block)
                self.assertIn("GOOGLE_CHAT_WEBHOOK_URL", names)
                self.assertIn(
                    "GOOGLE_CHAT_WEBHOOK_URL: ${{ secrets.GOOGLE_CHAT_WEBHOOK_URL }}",
                    block,
                )

    def test_kakao_secret_names_remain_commented_for_reenable(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=path.name):
                text = path.read_text(encoding="utf-8")
                block = notify_step_block(text)
                for name in KAKAO_ENV:
                    self.assertIn(f"# {name}: ${{{{ secrets.{name} }}}}", block)


if __name__ == "__main__":
    unittest.main()
