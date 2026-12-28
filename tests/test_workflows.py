"""워크플로가 카카오톡 시크릿을 넘기지 않고, Google Chat은 국내 수집 또는 대체 알림에서만 보내는지 확인한다."""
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
JOB_HEADER = re.compile(r"(?m)^  ([A-Za-z0-9_]+):\n")


def job_block(text, job_name):
    matches = list(JOB_HEADER.finditer(text))
    for i, match in enumerate(matches):
        if match.group(1) != job_name:
            continue
        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        return text[start:end]
    raise AssertionError(f"{job_name} 작업이 없습니다.")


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
    def test_monitor_collect_does_not_send_google_chat(self):
        text = MONITOR.read_text(encoding="utf-8")
        collect = job_block(text, "collect")
        self.assertNotIn("GOOGLE_CHAT_WEBHOOK_URL", collect)
        self.assertNotIn("--fallback", collect)
        self.assertNotIn("- name: 신규 공고 알림", collect)
        self.assertIn("data/pending_notify.json", collect)
        self.assertIn("--pending-count", collect)
        self.assertIn("kr-fill.yml", text)

    def test_pages_deploy_does_not_wait_for_fallback(self):
        text = MONITOR.read_text(encoding="utf-8")
        deploy = job_block(text, "deploy")
        self.assertIn("needs: collect", deploy)
        self.assertNotIn("fallback_notify", deploy)
        self.assertNotIn("--fallback", deploy)
        self.assertNotIn("wait-seconds", deploy)

    def test_fallback_job_waits_then_sends_remaining(self):
        text = MONITOR.read_text(encoding="utf-8")
        fallback = job_block(text, "fallback_notify")
        self.assertIn("needs: collect", fallback)
        self.assertIn("pending_unnotified != '0'", fallback)
        self.assertIn("--fallback", fallback)
        self.assertIn("--wait-seconds 600", fallback)
        self.assertIn("--poll-seconds 60", fallback)
        self.assertIn("--sync-ref", fallback)
        self.assertIn("GOOGLE_CHAT_WEBHOOK_URL", fallback)
        self.assertIn("data/pending_notify.json", fallback)
        self.assertIn("data/notified.json", fallback)
        self.assertIn("--reconcile-ref", fallback)
        self.assertIn("bid-monitor-fallback-notify", fallback)
        self.assertNotIn("bid-monitor-pages", fallback)
        names = active_env_names(fallback)
        for name in KAKAO_ENV:
            self.assertNotIn(name, names)

    def test_fallback_wait_does_not_hold_pages_or_kr_fill_concurrency(self):
        monitor = MONITOR.read_text(encoding="utf-8")
        kr_fill = KR_FILL.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(?m)^concurrency:\n", monitor))
        collect = job_block(monitor, "collect")
        deploy = job_block(monitor, "deploy")
        fallback = job_block(monitor, "fallback_notify")
        self.assertIn("group: bid-monitor-pages", collect)
        self.assertIn("group: bid-monitor-pages", deploy)
        self.assertIn("group: bid-monitor-fallback-notify", fallback)
        self.assertIn("group: bid-monitor-kr", kr_fill)
        self.assertNotIn("bid-monitor-fallback-notify", kr_fill)
        self.assertNotIn("bid-monitor-pages", kr_fill)
        self.assertIsNone(re.search(r"(?m)^on:\n(?:  .*\n)*?  push:", kr_fill))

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

    def test_kr_fill_pages_runs_on_hosted_runner_after_fill(self):
        text = KR_FILL.read_text(encoding="utf-8")
        fill = job_block(text, "fill")
        pages = job_block(text, "pages")
        deploy = job_block(text, "deploy")
        self.assertIn("runs-on: [self-hosted, box-kr]", fill)
        self.assertIn("run.py --kr-only", fill)
        self.assertIn("site/data.json", fill)
        self.assertIn("data/pending_notify.json", fill)
        self.assertIn("data/notified.json", fill)
        self.assertIn("- name: 신규 공고 알림", fill)
        self.assertNotIn("upload-pages-artifact", fill)
        self.assertNotIn("configure-pages", fill)
        self.assertNotIn("deploy-pages", fill)
        self.assertNotIn("정적 파일 캐시 무효화", fill)
        self.assertIn("needs: fill", pages)
        self.assertIn("runs-on: ubuntu-latest", pages)
        self.assertIn("needs.fill.outputs.sha", pages)
        self.assertIn("정적 파일 캐시 무효화", pages)
        self.assertIn("configure-pages", pages)
        self.assertIn("upload-pages-artifact", pages)
        self.assertNotIn("self-hosted", pages)
        self.assertIn("needs: pages", deploy)
        self.assertIn("runs-on: ubuntu-latest", deploy)
        self.assertIn("deploy-pages", deploy)
        self.assertNotIn("self-hosted", deploy)
        self.assertNotIn("--fallback", text)
        self.assertNotIn("wait-seconds", text)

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
