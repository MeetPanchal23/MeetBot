import asyncio
import gc
import shutil
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import requests

import config

TEST_DB = Path(__file__).parent / "test_vacancy_lifecycle.db"
TEST_RESUME_DIR = Path(__file__).parent / "test_vacancy_resumes"
config.DB_FILE = TEST_DB
config.RESUME_STORAGE_DIR = TEST_RESUME_DIR

import bot
import chat_cleaner
import job_scraper
import vacancy_verifier


def _make_open_html(title="React Developer", extra=""):
    return f"""
    <html><body>
      <h1>{title}</h1>
      <p>We are hiring for {title} in Ahmedabad.</p>
      {extra}
      <a href="/apply" class="btn">Apply Now</a>
    </body></html>
    """


def _make_closed_html(reason="This job is closed and no longer accepting applications."):
    return f"""
    <html><body>
      <h1>React Developer</h1>
      <div class="alert">{reason}</div>
    </body></html>
    """


class TestVacancyLifecycle(unittest.TestCase):
    def setUp(self):
        gc.collect()
        config.DB_FILE = TEST_DB
        config.RESUME_STORAGE_DIR = TEST_RESUME_DIR
        if TEST_DB.exists():
            TEST_DB.unlink()
        if TEST_RESUME_DIR.exists():
            shutil.rmtree(TEST_RESUME_DIR, ignore_errors=True)
        chat_cleaner.init_db()
        bot._SCAN_LOCK = None

    def tearDown(self):
        gc.collect()
        if TEST_DB.exists():
            try:
                TEST_DB.unlink()
            except Exception:
                pass
        if TEST_RESUME_DIR.exists():
            shutil.rmtree(TEST_RESUME_DIR, ignore_errors=True)

    def _mock_resp(self, status_code=200, text="", url="https://careers.abctech.in/jobs/react-1", json_data=None):
        r = MagicMock()
        r.status_code = status_code
        r.text = text
        r.url = url
        if json_data is not None:
            r.json.return_value = json_data
        return r

    def test_01_new_job_published_and_application_available_open(self):
        with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(200, _make_open_html())):
            res = vacancy_verifier.verify_vacancy_status({
                "apply_url": "https://careers.abctech.in/jobs/react-1",
                "original_url": "https://careers.abctech.in/jobs/react-1",
            })
        self.assertEqual(res.vacancy_status, vacancy_verifier.STATUS_OPEN)
        self.assertTrue(res.is_accepting_applications)
        self.assertEqual(res.http_status, 200)
        self.assertGreaterEqual(res.confidence, 0.8)

    def test_02_job_remains_open_after_three_days_no_repeat_notifications(self):
        three_days_ago = time.time() - (3 * 86400)
        job_id, is_new = chat_cleaner.save_job_opportunity({
            "job_uid": "abc-react-3d",
            "platform_job_id": "R-101",
            "track": "full_stack",
            "title": "React Developer",
            "company": "ABC Technologies",
            "location": "Ahmedabad",
            "work_mode": "Hybrid",
            "apply_url": "https://careers.abctech.in/jobs/react-1",
            "original_url": "https://careers.abctech.in/jobs/react-1",
            "source": "Company Career Page",
            "vacancy_status": vacancy_verifier.STATUS_OPEN,
            "is_accepting_applications": True,
            "notified_telegram": 1,
            "notified_email": 1,
            "last_verified_at": three_days_ago,
        })
        self.assertTrue(is_new)

        async def run_check():
            app = MagicMock()
            app.bot = MagicMock()
            app.bot.send_message = AsyncMock()
            app.bot.send_photo = AsyncMock()
            with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(200, _make_open_html())), \
                 patch.object(config, "get_subscribers", return_value={12345}), \
                 patch("smtplib.SMTP_SSL") as mock_ssl:
                rv = await bot.reverify_active_vacancies(app, notify_telegram=True, notify_email=True)
                self.assertEqual(rv["checked"], 1)
                self.assertEqual(rv["still_open"], 1)
                self.assertEqual(rv["closed_transitions"], 0)
                app.bot.send_message.assert_not_called()
                app.bot.send_photo.assert_not_called()
                mock_ssl.assert_not_called()

        asyncio.run(run_check())
        rec = chat_cleaner.get_job_by_id(job_id)
        self.assertEqual(rec["vacancy_status"], vacancy_verifier.STATUS_OPEN)

    def test_03_company_explicitly_closes_vacancy_even_on_http_200_and_blocks_notification(self):
        # HTTP 200 with explicit closure text must be CLOSED, never OPEN!
        with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(200, _make_closed_html())):
            res = vacancy_verifier.verify_vacancy_status({"apply_url": "https://careers.abctech.in/jobs/react-1"})
        self.assertEqual(res.vacancy_status, vacancy_verifier.STATUS_CLOSED)
        self.assertFalse(res.is_accepting_applications)

        # Also verify CLOSED job discovered in scan is saved historically but NOT notified
        closed_listing = job_scraper.classify_and_filter_job(
            job_scraper.JobListing(
                title="React Developer",
                company="ABC Technologies",
                location="Ahmedabad",
                description="React, JavaScript",
                apply_url="https://careers.abctech.in/jobs/react-closed",
                source="Company Career Page",
            )
        )

        async def run_scan():
            app = MagicMock()
            app.bot = MagicMock()
            app.bot.username = "MeetTestBot"
            app.bot.send_message = AsyncMock()
            app.bot.send_photo = AsyncMock()
            with patch.object(config, "get_subscribers", return_value={12345}), \
                 patch("job_scraper.fetch_all_jobs_with_report", return_value=([closed_listing], {"Company": {"status": "ok", "count": 1}})), \
                 patch("vacancy_verifier.requests.get", return_value=self._mock_resp(200, _make_closed_html())), \
                 patch("smtplib.SMTP_SSL") as mock_ssl:
                stats = await bot.execute_job_hunter_scan(app, trigger_mode="test_closed")
                self.assertEqual(stats["new_saved"], 1)
                self.assertEqual(stats["new_open"], 0)
                self.assertEqual(stats["new_closed_skipped"], 1)
                self.assertEqual(stats["telegram_sent"], 0)
                app.bot.send_message.assert_not_called()
                mock_ssl.assert_not_called()

        asyncio.run(run_scan())

    def test_04_temporarily_unavailable_page_marks_under_verification_not_closed(self):
        # Network timeout -> UNDER_VERIFICATION (retry)
        with patch("vacancy_verifier.requests.get", side_effect=requests.Timeout("timed out")):
            res_timeout = vacancy_verifier.verify_vacancy_status({
                "apply_url": "https://careers.abctech.in/jobs/react-1",
                "verification_attempts": 0,
            })
        self.assertEqual(res_timeout.vacancy_status, vacancy_verifier.STATUS_UNDER_VERIFICATION)
        self.assertFalse(res_timeout.is_accepting_applications)

        # HTTP 503 temporary server error -> UNDER_VERIFICATION (not CLOSED)
        with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(503, "Service Unavailable")):
            res_503 = vacancy_verifier.verify_vacancy_status({
                "apply_url": "https://careers.abctech.in/jobs/react-1",
                "verification_attempts": 0,
            })
        self.assertEqual(res_503.vacancy_status, vacancy_verifier.STATUS_UNDER_VERIFICATION)

        # Single 404 without confirmation -> UNDER_VERIFICATION; second 404 confirms CLOSED
        with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(404, "Not Found")):
            res_404_first = vacancy_verifier.verify_vacancy_status({
                "apply_url": "https://careers.abctech.in/jobs/react-1",
                "verification_attempts": 0,
            })
            res_404_second = vacancy_verifier.verify_vacancy_status({
                "apply_url": "https://careers.abctech.in/jobs/react-1",
                "verification_attempts": 1,
            })
        self.assertEqual(res_404_first.vacancy_status, vacancy_verifier.STATUS_UNDER_VERIFICATION)
        self.assertEqual(res_404_second.vacancy_status, vacancy_verifier.STATUS_CLOSED)

    def test_05_deadline_passed_checks_official_status_before_marking_expired(self):
        # Past deadline WITHOUT active apply control -> EXPIRED
        past_html_no_form = """
        <html><body>
          <h1>Python Developer</h1>
          <p>Application deadline: 2020-01-15</p>
          <p>Job summary only.</p>
        </body></html>
        """
        with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(200, past_html_no_form)):
            res_exp = vacancy_verifier.verify_vacancy_status({"apply_url": "https://example.com/job/1"})
        self.assertEqual(res_exp.vacancy_status, vacancy_verifier.STATUS_EXPIRED)
        self.assertFalse(res_exp.is_accepting_applications)

        # Past deadline string BUT official page still actively accepts submissions -> OPEN
        past_html_still_open = """
        <html><body>
          <h1>Python Developer</h1>
          <p>Application deadline: 2020-01-15</p>
          <button>Apply Now</button>
        </body></html>
        """
        with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(200, past_html_still_open)):
            res_open = vacancy_verifier.verify_vacancy_status({"apply_url": "https://example.com/job/1"})
        self.assertEqual(res_open.vacancy_status, vacancy_verifier.STATUS_OPEN)
        self.assertTrue(res_open.is_accepting_applications)

    def test_06_closed_vacancy_reopens_verified_and_notifies_again(self):
        old_time = time.time() - 30000
        job_id, _ = chat_cleaner.save_job_opportunity({
            "job_uid": "reopen-1",
            "platform_job_id": "RE-1",
            "track": "full_stack",
            "title": "React Developer",
            "company": "ABC Technologies",
            "location": "Ahmedabad",
            "work_mode": "Hybrid",
            "apply_url": "https://careers.abctech.in/jobs/react-1",
            "original_url": "https://careers.abctech.in/jobs/react-1",
            "source": "Company Career Page",
            "vacancy_status": vacancy_verifier.STATUS_CLOSED,
            "is_accepting_applications": False,
            "notified_telegram": 1,
            "notified_email": 1,
            "last_verified_at": old_time,
        })

        async def run_reopen():
            app = MagicMock()
            app.bot = MagicMock()
            app.bot.send_message = AsyncMock(return_value=True)
            with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(200, _make_open_html())), \
                 patch.object(config, "get_subscribers", return_value={12345}), \
                 patch.object(config, "SMTP_USER", "sender@gmail.com"), \
                 patch.object(config, "SMTP_APP_PASSWORD", "abcd1234efgh5678"), \
                 patch.object(config, "NOTIFICATION_EMAIL", "panchalmeet548@gmail.com"), \
                 patch("smtplib.SMTP_SSL") as mock_ssl:
                mock_server = MagicMock()
                mock_ssl.return_value.__enter__.return_value = mock_server
                rv = await bot.reverify_active_vacancies(app, notify_telegram=True, notify_email=True)
                self.assertEqual(rv["reopened_transitions"], 1)
                app.bot.send_message.assert_called_once()
                sent_text = app.bot.send_message.call_args.kwargs["text"]
                self.assertIn("VACANCY REOPENED", sent_text)
                mock_server.sendmail.assert_called_once()

        asyncio.run(run_reopen())
        rec = chat_cleaner.get_job_by_id(job_id)
        self.assertEqual(rec["vacancy_status"], vacancy_verifier.STATUS_OPEN)
        self.assertTrue(rec["is_accepting_applications"])

    def test_07_duplicate_job_from_another_platform_merges_into_original(self):
        job_id1, is_new1 = chat_cleaner.save_job_opportunity({
            "job_uid": "uid-internshala",
            "platform_job_id": "INT-55",
            "track": "full_stack",
            "title": "React Developer",
            "company": "ABC Technologies",
            "location": "Ahmedabad",
            "apply_url": "https://internshala.com/job/detail/abc-react",
            "original_url": "https://internshala.com/job/detail/abc-react",
            "source": "Internshala Jobs",
            "vacancy_status": vacancy_verifier.STATUS_OPEN,
            "is_accepting_applications": True,
        })
        self.assertTrue(is_new1)

        # Same company + title discovered on Freshersworld -> merges, does NOT create new row
        job_id2, is_new2 = chat_cleaner.save_job_opportunity({
            "job_uid": "uid-freshersworld",
            "platform_job_id": "FW-999",
            "track": "full_stack",
            "title": "React Developer",
            "company": "ABC Technologies",
            "location": "Ahmedabad",
            "apply_url": "https://freshersworld.com/jobs/abc-react",
            "original_url": "https://freshersworld.com/jobs/abc-react",
            "source": "Freshersworld",
            "application_deadline": "2026-12-30",
        })
        self.assertFalse(is_new2)
        self.assertEqual(job_id1, job_id2)

        merged = chat_cleaner.get_job_by_id(job_id1)
        self.assertIn("Internshala Jobs", merged["merged_sources"])
        self.assertIn("Freshersworld", merged["merged_sources"])
        self.assertEqual(merged["application_deadline"], "2026-12-30")

    def test_08_previously_notified_job_closes_sends_one_status_update_only(self):
        stale_time = time.time() - 3600
        job_id, _ = chat_cleaner.save_job_opportunity({
            "job_uid": "notify-close-1",
            "platform_job_id": "NC-1",
            "track": "full_stack",
            "title": "React Developer",
            "company": "ABC Technologies",
            "location": "Ahmedabad",
            "apply_url": "https://careers.abctech.in/jobs/react-1",
            "original_url": "https://careers.abctech.in/jobs/react-1",
            "source": "Company Career Page",
            "vacancy_status": vacancy_verifier.STATUS_OPEN,
            "is_accepting_applications": True,
            "notified_telegram": 1,
            "notified_email": 1,
            "last_verified_at": stale_time,
        })

        async def run_close():
            app = MagicMock()
            app.bot = MagicMock()
            app.bot.send_message = AsyncMock(return_value=True)

            # Cycle 1: Transitions OPEN -> CLOSED -> sends 1 TG + 1 Gmail alert
            with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(200, _make_closed_html())), \
                 patch.object(config, "get_subscribers", return_value={12345}), \
                 patch.object(config, "SMTP_USER", "sender@gmail.com"), \
                 patch.object(config, "SMTP_APP_PASSWORD", "abcd1234efgh5678"), \
                 patch.object(config, "NOTIFICATION_EMAIL", "panchalmeet548@gmail.com"), \
                 patch("smtplib.SMTP_SSL") as mock_ssl:
                mock_server = MagicMock()
                mock_ssl.return_value.__enter__.return_value = mock_server
                rv1 = await bot.reverify_active_vacancies(app, notify_telegram=True, notify_email=True)
                self.assertEqual(rv1["closed_transitions"], 1)
                app.bot.send_message.assert_called_once()
                sent_text = app.bot.send_message.call_args.kwargs["text"]
                self.assertIn("VACANCY STATUS UPDATE", sent_text)
                self.assertIn("Previous Status:</b> OPEN", sent_text)
                self.assertIn("Current Status:</b> <b>CLOSED</b>", sent_text)
                mock_server.sendmail.assert_called_once()

            app.bot.send_message.reset_mock()

            # Force re-check timestamp older than 6h and verify NO repeated alert is sent
            conn = chat_cleaner.get_connection()
            conn.execute("UPDATE jobs_seen SET last_verified_at = ? WHERE id = ?;", (time.time() - 30000, job_id))
            conn.commit()
            conn.close()

            with patch("vacancy_verifier.requests.get", return_value=self._mock_resp(200, _make_closed_html())), \
                 patch.object(config, "get_subscribers", return_value={12345}), \
                 patch("smtplib.SMTP_SSL") as mock_ssl2:
                rv2 = await bot.reverify_active_vacancies(app, notify_telegram=True, notify_email=True)
                self.assertEqual(rv2["closed_transitions"], 0)
                app.bot.send_message.assert_not_called()
                mock_ssl2.assert_not_called()

        asyncio.run(run_close())


if __name__ == "__main__":
    unittest.main()
