import asyncio
import gc
import shutil
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from docx import Document

import config

TEST_DB = Path(__file__).parent / "test_job_hunter.db"
TEST_RESUME_DIR = Path(__file__).parent / "test_private_resumes"
config.DB_FILE = TEST_DB
config.RESUME_STORAGE_DIR = TEST_RESUME_DIR

import bot
import chat_cleaner
import email_notifier
import job_engine
import job_scraper
import resume_manager
import vacancy_verifier


class TestJobHunterSystem(unittest.TestCase):
    def setUp(self):
        gc.collect()
        config.DB_FILE = TEST_DB
        config.RESUME_STORAGE_DIR = TEST_RESUME_DIR
        if TEST_DB.exists():
            TEST_DB.unlink()
        if TEST_RESUME_DIR.exists():
            shutil.rmtree(TEST_RESUME_DIR, ignore_errors=True)
        chat_cleaner.init_db()
        bot._SCHEDULER_TASK = None
        bot._CLEANER_TASK = None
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

    def test_resume_parsing_from_assets_pdf_and_docx_replacement(self):
        profile = resume_manager.ensure_default_resume_loaded()
        self.assertIsNotNone(profile)
        self.assertEqual(profile["full_name"], "Meet Panchal")
        self.assertEqual(profile["email"], "panchalmeet23450@gmail.com")
        self.assertEqual(profile["phone"], "+91 8160182439")
        self.assertIn("Decent Infoways", profile["current_company"])
        self.assertTrue(any("Moltech" in e["company"] for e in profile["experiences"]))
        self.assertTrue(any("TechMicra" in e["company"] for e in profile["experiences"]))
        self.assertTrue(any("Bsc." in e["degree"] for e in profile["education"]))
        self.assertIn("React.js", profile["skills"]["all"])
        self.assertTrue(Path(profile["stored_path"]).exists())

        docx_path = TEST_RESUME_DIR / "tmp_upload.docx"
        TEST_RESUME_DIR.mkdir(parents=True, exist_ok=True)
        doc = Document()
        doc.add_paragraph("Meet Panchal")
        doc.add_paragraph("Location: Gandhinagar | Email: panchalmeet23450@gmail.com | +91 8160182439")
        doc.add_paragraph("TECHNICAL SKILLS")
        doc.add_paragraph("Python, Django, React.js, Next.js, MongoDB, SQL Server")
        doc.save(str(docx_path))

        updated = resume_manager.ingest_resume_bytes(docx_path.read_bytes(), "Meet_Updated.docx")
        self.assertEqual(updated["source_filename"], "Meet_Updated.docx")
        self.assertIn("Next.js", updated["skills"]["all"])

    def test_08_location_preferences_ahmedabad_gandhinagar_remote_hybrid(self):
        self.assertTrue(job_scraper.matches_location_preference("Ahmedabad, Gujarat")[0])
        self.assertTrue(job_scraper.matches_location_preference("Gandhinagar, Gujarat")[0])
        self.assertTrue(job_scraper.matches_location_preference("Work from home")[0])
        self.assertTrue(job_scraper.matches_location_preference("Remote (Worldwide)")[0])
        self.assertTrue(job_scraper.matches_location_preference("Hybrid - India")[0])

        self.assertFalse(job_scraper.matches_location_preference("Noida")[0])
        self.assertFalse(job_scraper.matches_location_preference("Pune")[0])
        self.assertFalse(job_scraper.matches_location_preference("Remote (US Only)")[0])
        self.assertFalse(job_scraper.matches_location_preference("Remote, Canada; Remote, United States")[0])
        self.assertFalse(job_scraper.matches_location_preference("New York, NY (hybrid)")[0])
        self.assertFalse(job_scraper.matches_location_preference("Hybrid - San Francisco, CA")[0])
        self.assertFalse(job_scraper.matches_location_preference("Hybrid")[0])
        self.assertFalse(job_scraper.matches_location_preference("Remote (Jordan)")[0])
        self.assertFalse(job_scraper.matches_location_preference("Remote, Israel")[0])
        self.assertFalse(job_scraper.matches_location_preference("Remote, AMER")[0])
        self.assertFalse(
            job_scraper.matches_location_preference(
                "Remote (Anywhere)",
                title="Python Developer",
                description="Must reside in the United States. US only.",
            )[0]
        )
        self.assertTrue(job_scraper.matches_location_preference("Sanand, Gujarat")[0])

    def test_09_and_10_dual_track_separation_and_eligibility(self):
        # Test 10: Track 1 Professional Full Stack in Ahmedabad
        fs_job = job_scraper.JobListing(
            title="Full Stack Developer (React + Laravel)",
            company="Gujarat Tech Pvt Ltd",
            location="Ahmedabad",
            salary="₹4–6 LPA",
            description="Looking for Full Stack Developer with React, Python, SQL, REST API.",
            apply_url="https://example.com/jobs/fs1",
            source="Company Career Page",
        )
        res_fs = job_scraper.classify_and_filter_job(fs_job)
        self.assertIsNotNone(res_fs)
        self.assertEqual(res_fs.track, "full_stack")
        self.assertNotIn("fresher", res_fs.experience_req.lower())

        # Track 1 rejects pure student internship
        fs_intern = job_scraper.JobListing(
            title="Full Stack Development Intern",
            company="Some Agency",
            location="Ahmedabad",
            apply_url="https://example.com/internship/fs-intern",
            source="Internshala",
            is_internship=True,
        )
        self.assertIsNone(job_scraper.classify_and_filter_job(fs_intern))

        # Test 9: Track 2 AI/ML fresher & paid internship included without requiring AI experience
        ai_intern = job_scraper.JobListing(
            title="Generative AI & LLM Intern",
            company="AI Labs India",
            location="Work from home",
            salary="₹15,000 /month",
            description="Fresher friendly AI/ML internship. Training provided on LangChain, RAG, and Python.",
            apply_url="https://example.com/internship/ai1",
            source="Internshala",
            is_internship=True,
        )
        res_ai = job_scraper.classify_and_filter_job(ai_intern)
        self.assertIsNotNone(res_ai)
        self.assertEqual(res_ai.track, "ai_ml")
        self.assertTrue(res_ai.provides_training)

    def test_personalized_drafts_and_telegram_buttons_layout(self):
        profile = resume_manager.ensure_default_resume_loaded()
        fs_job = job_scraper.classify_and_filter_job(
            job_scraper.JobListing(
                title="Full Stack Developer",
                company="ABC Technologies",
                location="Ahmedabad, Gujarat",
                salary="₹4–6 LPA",
                description="React, Python, SQL, REST API",
                apply_url="https://example.com/fs",
                source="Company Career Page",
                posted_date="2026-12-01",
                poster_url="https://example.com/logo.png",
            )
        )
        m_fs = job_engine.score_job_against_profile(fs_job, profile)
        subj_fs, body_fs = job_engine.generate_application_draft(fs_job, profile, m_fs)
        self.assertIn("Decent Infoways", body_fs)

        rec = {
            "id": 1,
            "track": "full_stack",
            "company": fs_job.company,
            "title": fs_job.title,
            "location": fs_job.location,
            "work_mode": "Hybrid",
            "salary": fs_job.salary,
            "experience_eligibility": m_fs["experience_eligibility"],
            "match_score": m_fs["match_score"],
            "required_skills": m_fs["required_skills"],
            "source": fs_job.source,
            "posted_date": fs_job.posted_date,
            "apply_url": fs_job.apply_url,
            "draft_subject": subj_fs,
            "draft_body": body_fs,
        }
        tg_text = job_engine.format_telegram_job_alert(rec)
        self.assertIn("NEW JOB FOUND!", tg_text)
        self.assertIn("Required Skills:", tg_text)
        self.assertIn("Posted:", tg_text)

        kb = bot.get_job_action_keyboard(1, fs_job.apply_url)
        labels = [btn.text for row in kb.inline_keyboard for btn in row]
        self.assertIn("APPLY NOW", labels)
        self.assertIn("JOB DETAILS", labels)
        self.assertIn("SAVE JOB", labels)

    def test_01_to_07_scheduler_startup_auto_scan_silent_empty_and_restart_dedup(self):
        self.assertEqual(config.JOB_SCAN_INTERVAL_SECONDS, 900)  # 15 minutes

        sample_job = job_scraper.classify_and_filter_job(
            job_scraper.JobListing(
                title="AI/ML Engineer Trainee",
                company="Navrachna AI",
                location="Ahmedabad, Gujarat",
                salary="₹3,60,000 /year",
                description="Python, Machine Learning, NLP, LLM training provided.",
                apply_url="https://example.com/jobs/nav-ai",
                original_url="https://example.com/jobs/nav-ai",
                source="Freshersworld",
                platform_job_id="FW-9901",
                posted_date="2026-12-01",
                poster_url="https://example.com/poster.png",
                is_fresher=True,
            )
        )

        async def run_flow():
            app = MagicMock()
            app.bot = MagicMock()
            app.bot.username = "MeetTestBot"
            app.bot.send_photo = AsyncMock(return_value=True)
            app.bot.send_message = AsyncMock(return_value=True)
            app.bot.set_my_name = AsyncMock()
            app.bot.set_my_short_description = AsyncMock()
            app.bot.set_my_description = AsyncMock()

            # TEST 1: post_init automatically starts single-instance scheduler & cleaner
            with patch.object(bot, "job_hunter_watcher_loop", new=lambda a: asyncio.sleep(0.01)), \
                 patch.object(bot, "auto_delete_loop", new=lambda a: asyncio.sleep(0.01)):
                await bot.post_init(app)
                self.assertIsNotNone(bot._SCHEDULER_TASK)
                first_task = bot._SCHEDULER_TASK
                await bot.post_init(app)  # second call does not spawn duplicate while active
                if not first_task.done():
                    self.assertIs(bot._SCHEDULER_TASK, first_task)

            # TEST 2, 3, 4: Automatic scan discovers new OPEN job -> notifies Telegram & Gmail
            open_vres = vacancy_verifier.VacancyVerificationResult(
                vacancy_status=vacancy_verifier.STATUS_OPEN,
                is_accepting_applications=True,
                http_status=200,
                confidence=0.90,
                evidence="Mock verified active application CTA",
                application_deadline="2026-12-30",
            )
            with patch.object(config, "get_subscribers", return_value={12345}), \
                 patch.object(config, "SMTP_USER", "sender@gmail.com"), \
                 patch.object(config, "SMTP_APP_PASSWORD", "abcd1234efgh5678"), \
                 patch.object(config, "NOTIFICATION_EMAIL", "panchalmeet548@gmail.com"), \
                 patch("job_scraper.fetch_all_jobs_with_report", return_value=([sample_job], {"Freshersworld": {"status": "ok", "count": 1}})), \
                 patch("vacancy_verifier.verify_vacancy_status", return_value=open_vres), \
                 patch("smtplib.SMTP_SSL") as mock_ssl:
                mock_server = MagicMock()
                mock_ssl.return_value.__enter__.return_value = mock_server

                stats1 = await bot.execute_job_hunter_scan(app, trigger_mode="auto_cycle_1")
                self.assertEqual(stats1["new_saved"], 1)
                self.assertEqual(stats1["telegram_sent"], 1)
                self.assertTrue(stats1["email_sent"])
                mock_server.sendmail.assert_called_once()
                self.assertEqual(mock_server.sendmail.call_args[0][1], ["panchalmeet548@gmail.com"])
                self.assertEqual(app.bot.send_photo.call_count + app.bot.send_message.call_count, 1)

            # Reset mocks to test TEST 5, 6, 7
            app.bot.send_photo.reset_mock()
            app.bot.send_message.reset_mock()

            # TEST 6 & 7: Same job (even with ?utm_source=test) after simulated restart -> 0 notifications
            dup_job = job_scraper.classify_and_filter_job(
                job_scraper.JobListing(
                    title="AI/ML Engineer Trainee",
                    company="Navrachna AI",
                    location="Ahmedabad, Gujarat",
                    salary="₹3,60,000 /year",
                    description="Python, Machine Learning, NLP, LLM training provided.",
                    apply_url="https://example.com/jobs/nav-ai?utm_source=repeat",
                    original_url="https://example.com/jobs/nav-ai?utm_source=repeat",
                    source="Freshersworld",
                    platform_job_id="FW-9901",
                    is_fresher=True,
                )
            )
            bot._SCAN_LOCK = None  # simulate fresh process restart
            with patch.object(config, "get_subscribers", return_value={12345}), \
                 patch("job_scraper.fetch_all_jobs_with_report", return_value=([dup_job], {"Freshersworld": {"status": "ok", "count": 1}})), \
                 patch("smtplib.SMTP_SSL") as mock_ssl_dup:
                stats2 = await bot.execute_job_hunter_scan(app, trigger_mode="auto_cycle_2")
                self.assertEqual(stats2["new_saved"], 0)
                self.assertEqual(stats2["telegram_sent"], 0)
                self.assertFalse(stats2["email_sent"])
                app.bot.send_photo.assert_not_called()
                app.bot.send_message.assert_not_called()
                mock_ssl_dup.assert_not_called()

            # TEST 5: Empty scan -> strictly silent (no TG, no Gmail)
            with patch.object(config, "get_subscribers", return_value={12345}), \
                 patch("job_scraper.fetch_all_jobs_with_report", return_value=([], {"Freshersworld": {"status": "ok", "count": 0}})), \
                 patch("smtplib.SMTP_SSL") as mock_ssl_empty:
                stats3 = await bot.execute_job_hunter_scan(app, trigger_mode="auto_cycle_3")
                self.assertEqual(stats3["new_saved"], 0)
                app.bot.send_photo.assert_not_called()
                app.bot.send_message.assert_not_called()
                mock_ssl_empty.assert_not_called()

            logs = chat_cleaner.get_recent_scan_logs(limit=5)
            self.assertEqual(len(logs), 3)

        asyncio.run(run_flow())

    def test_company_cooldown_blocks_same_company_repeat_and_rotates_funny_messages(self):
        job_a = job_scraper.classify_and_filter_job(
            job_scraper.JobListing(
                title="Full Stack Developer",
                company="Red Technology Pvt. Ltd.",
                location="Ahmedabad",
                description="React, Python, SQL",
                apply_url="https://example.com/red/fs?utm_source=portal",
                original_url="https://example.com/red/fs?utm_source=portal",
                source="Internshala Jobs",
                platform_job_id="RED-1",
            )
        )
        job_b_same_company = job_scraper.classify_and_filter_job(
            job_scraper.JobListing(
                title="Python Backend Developer",
                company="Red Technology",
                location="Ahmedabad",
                description="Python, Django, SQL",
                apply_url="https://example.com/red/py?utm_source=portal2",
                original_url="https://example.com/red/py?utm_source=portal2",
                source="Internshala Jobs",
                platform_job_id="RED-2",
            )
        )

        async def run_cooldown():
            app = MagicMock()
            app.bot = MagicMock()
            app.bot.username = "MeetTestBot"
            app.bot.send_photo = AsyncMock(return_value=True)
            app.bot.send_message = AsyncMock(return_value=True)

            open_vres = vacancy_verifier.VacancyVerificationResult(
                vacancy_status=vacancy_verifier.STATUS_OPEN,
                is_accepting_applications=True,
                http_status=200,
                confidence=0.95,
                evidence="Verified open",
            )

            with patch.object(config, "get_subscribers", return_value={12345}), \
                 patch.object(config, "COMPANY_COOLDOWN_HOURS", 24.0), \
                 patch("job_scraper.fetch_all_jobs_with_report", return_value=([job_a, job_b_same_company], {"Internshala": {"status": "ok", "count": 2}})), \
                 patch("vacancy_verifier.verify_vacancy_status", return_value=open_vres):
                stats1 = await bot.execute_job_hunter_scan(app, trigger_mode="cycle_1", notify_telegram=True, notify_email=False)
                # Only 1 job sent for Red Technology within cooldown window
                self.assertEqual(stats1["telegram_sent"], 1)
                self.assertEqual(len(chat_cleaner.get_pending_telegram_jobs()), 0)

            app.bot.send_message.reset_mock()
            # Same URL with different query param is also caught by normalized URL dedup
            self.assertTrue(
                chat_cleaner.is_job_seen(
                    "different-uid",
                    apply_url="https://example.com/red/fs?utm_source=different",
                )
            )

            # Empty scan messages rotate cleanly across cycles
            m1 = bot._build_empty_scan_status_message("2026-12-10 12:00 IST", 15, 1)
            m2 = bot._build_empty_scan_status_message("2026-12-10 12:15 IST", 15, 2)
            self.assertNotEqual(m1, m2)
            self.assertIn("15 min", m1)

        asyncio.run(run_cooldown())


if __name__ == "__main__":
    unittest.main()
