import gc
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from docx import Document

import config

TEST_DB = Path(__file__).parent / "test_job_hunter.db"
TEST_RESUME_DIR = Path(__file__).parent / "test_private_resumes"
config.DB_FILE = TEST_DB
config.RESUME_STORAGE_DIR = TEST_RESUME_DIR

import chat_cleaner
import resume_manager
import job_scraper
import job_engine
import email_notifier


class TestJobHunterSystem(unittest.TestCase):
    def setUp(self):
        gc.collect()
        if TEST_DB.exists():
            TEST_DB.unlink()
        if TEST_RESUME_DIR.exists():
            shutil.rmtree(TEST_RESUME_DIR, ignore_errors=True)
        chat_cleaner.init_db()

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
        self.assertIn("Django", profile["skills"]["all"])
        self.assertIn("Laravel", profile["skills"]["all"])
        self.assertTrue(Path(profile["stored_path"]).exists())

        # Create a temporary DOCX and verify replacement works securely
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
        self.assertIn("MongoDB", updated["skills"]["all"])

    def test_location_preferences_ahmedabad_gandhinagar_remote_hybrid(self):
        self.assertTrue(job_scraper.matches_location_preference("Ahmedabad")[0])
        self.assertTrue(job_scraper.matches_location_preference("Gandhinagar, Gujarat")[0])
        self.assertTrue(job_scraper.matches_location_preference("Work from home")[0])
        self.assertTrue(job_scraper.matches_location_preference("Remote (Worldwide)")[0])
        self.assertTrue(job_scraper.matches_location_preference("Hybrid - India")[0])

        self.assertFalse(job_scraper.matches_location_preference("Noida")[0])
        self.assertFalse(job_scraper.matches_location_preference("Pune")[0])
        self.assertFalse(job_scraper.matches_location_preference("Remote (US Only)")[0])

    def test_dual_track_separation_and_eligibility(self):
        # Track 1: Professional Full Stack in Ahmedabad -> Accepted
        fs_job = job_scraper.JobListing(
            title="Full Stack Developer (React + Laravel)",
            company="Gujarat Tech Pvt Ltd",
            location="Ahmedabad",
            salary="₹4,50,000 /year",
            description="Looking for Full Stack Developer with React, PHP, Laravel, MySQL.",
            apply_url="https://example.com/jobs/fs1",
            source="TestFeed",
        )
        res_fs = job_scraper.classify_and_filter_job(fs_job)
        self.assertIsNotNone(res_fs)
        self.assertEqual(res_fs.track, "full_stack")

        # Track 1: Pure student internship for Web Dev -> Filtered out in Track 1
        fs_intern = job_scraper.JobListing(
            title="Full Stack Development Intern",
            company="Some Agency",
            location="Ahmedabad",
            apply_url="https://example.com/internship/fs-intern",
            source="TestFeed",
            is_internship=True,
        )
        self.assertIsNone(job_scraper.classify_and_filter_job(fs_intern))

        # Track 2: AI/ML Paid Internship with Training -> Accepted as Track 2
        ai_intern = job_scraper.JobListing(
            title="Generative AI & LLM Intern",
            company="AI Labs India",
            location="Work from home",
            salary="₹15,000 /month",
            description="Fresher friendly AI/ML internship. Training provided on LangChain, RAG, and Python.",
            apply_url="https://example.com/internship/ai1",
            source="TestFeed",
            is_internship=True,
        )
        res_ai = job_scraper.classify_and_filter_job(ai_intern)
        self.assertIsNotNone(res_ai)
        self.assertEqual(res_ai.track, "ai_ml")
        self.assertTrue(res_ai.provides_training)

    def test_personalized_drafts_honest_separation(self):
        profile = resume_manager.ensure_default_resume_loaded()

        fs_job = job_scraper.classify_and_filter_job(
            job_scraper.JobListing(
                title="Python Django & React Developer",
                company="Gandhinagar Cloud",
                location="Gandhinagar",
                salary="₹5,00,000 /year",
                description="Python, Django, React, MySQL, REST API",
                apply_url="https://example.com/fs",
                source="Test",
            )
        )
        m_fs = job_engine.score_job_against_profile(fs_job, profile)
        subj_fs, body_fs = job_engine.generate_application_draft(fs_job, profile, m_fs)
        self.assertIn("Python Django & React Developer", subj_fs)
        self.assertIn("Decent Infoways", body_fs)
        self.assertIn("Moltech", body_fs)

        ai_job = job_scraper.classify_and_filter_job(
            job_scraper.JobListing(
                title="AI/ML Engineer Trainee",
                company="FutureAI",
                location="Hybrid (Ahmedabad)",
                salary="₹18,000 /month",
                description="Looking for AI/ML fresher / trainee. Training on PyTorch, RAG, and LLM.",
                apply_url="https://example.com/ai",
                source="Test",
                is_fresher=True,
            )
        )
        m_ai = job_engine.score_job_against_profile(ai_job, profile)
        subj_ai, body_ai = job_engine.generate_application_draft(ai_job, profile, m_ai)
        self.assertIn("AI/ML", subj_ai)
        self.assertIn("transitioning into Artificial Intelligence and Machine Learning", body_ai)
        self.assertIn("internship, fresher, or entry-level", body_ai)
        self.assertNotIn("years of AI/ML experience", body_ai.lower())

    def test_email_layout_dedup_and_mocked_smtp_delivery(self):
        profile = resume_manager.ensure_default_resume_loaded()
        job = job_scraper.classify_and_filter_job(
            job_scraper.JobListing(
                title="AI/ML Fresher Developer",
                company="Navrachna AI",
                location="Ahmedabad",
                salary="₹3,60,000 /year",
                description="Python, Machine Learning, NLP, LLM training provided.",
                apply_url="https://example.com/nav-ai",
                source="Test",
                is_fresher=True,
            )
        )
        m = job_engine.score_job_against_profile(job, profile)
        subj, body = job_engine.generate_application_draft(job, profile, m)

        job_id, is_new = chat_cleaner.save_job_opportunity({
            "job_uid": job.job_uid,
            "track": job.track,
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "work_mode": job.work_mode,
            "salary": job.salary,
            "experience_req": m["experience_eligibility"],
            "match_score": m["match_score"],
            "matched_skills": m["matched_skills"],
            "missing_skills": m["missing_skills"],
            "training_notes": m["training_notes"],
            "apply_url": job.apply_url,
            "source": job.source,
            "description": job.description,
            "draft_subject": subj,
            "draft_body": body,
        })
        self.assertTrue(is_new)
        self.assertGreater(job_id, 0)
        # Duplicate save must be blocked
        _, is_new_again = chat_cleaner.save_job_opportunity({
            "job_uid": job.job_uid,
            "track": job.track,
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "apply_url": job.apply_url,
            "source": job.source,
        })
        self.assertFalse(is_new_again)

        saved = chat_cleaner.get_job_by_id(job_id)
        saved["experience_eligibility"] = m["experience_eligibility"]
        email_subj, html_body, plain_body = email_notifier.build_job_digest_email([saved], bot_username="MeetTestBot")
        self.assertIn("Navrachna AI", html_body)
        self.assertIn("₹3,60,000 /year", html_body)
        self.assertIn("<details", html_body)
        self.assertIn("Read More", html_body)
        self.assertIn("https://t.me/MeetTestBot?start=job_", html_body)
        self.assertIn("panchalmeet548@gmail.com", html_body)

        # Verify mocked SMTP sends exclusively to panchalmeet548@gmail.com
        with patch.object(config, "SMTP_USER", "sender@gmail.com"), \
             patch.object(config, "SMTP_APP_PASSWORD", "abcd1234efgh5678"), \
             patch.object(config, "NOTIFICATION_EMAIL", "panchalmeet548@gmail.com"), \
             patch("smtplib.SMTP_SSL") as mock_ssl:
            mock_server = MagicMock()
            mock_ssl.return_value.__enter__.return_value = mock_server
            ok, msg = email_notifier.send_job_notification_email([saved], bot_username="MeetTestBot")
            self.assertTrue(ok)
            self.assertIn("panchalmeet548@gmail.com", msg)
            mock_server.sendmail.assert_called_once()
            args = mock_server.sendmail.call_args[0]
            self.assertEqual(args[1], ["panchalmeet548@gmail.com"])


if __name__ == "__main__":
    unittest.main()
