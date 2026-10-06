import os
import sys
import uuid
import json
import tempfile
import sqlite3
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from services.auth_service import hash_password, ensure_demo_user, DEMO_SEEDED_LECTURES
from services.task_repository import (
    initialize_database,
    create_user,
    create_task,
    update_task,
    get_user_dashboard_stats,
    get_user_by_id,
)

def run_phase6_e2e_verification():
    print("=== STARTING PHASE 6 END-TO-END VERIFICATION ===")

    tmpdir = tempfile.mkdtemp()
    test_db = os.path.join(tmpdir, "test_tasks.db")
    test_output_dir = Path(tmpdir) / "output"
    test_output_dir.mkdir(parents=True, exist_ok=True)

    try:
        with patch("services.task_repository.DB_PATH", test_db), \
             patch("services.task_repository.DB_DIR", tmpdir), \
             patch("services.task_repository.OUTPUT_DIR", test_output_dir), \
             patch("config.DB_PATH", test_db), \
             patch("config.DB_DIR", tmpdir), \
             patch("config.OUTPUT_DIR", test_output_dir):
            initialize_database()

            # STEP 1: VERIFY NEW USER FLOW
            salt = "a" * 32
            p_hash, _ = hash_password("Password123!", salt=salt)
            user_a = create_user("fresh_user_a@lectra.ai", "Fresh User A", p_hash, salt)

            stats_a_0 = get_user_dashboard_stats(user_a["id"])
            assert stats_a_0["total_lectures"] == 0, f"Expected 0, got {stats_a_0['total_lectures']}"
            assert stats_a_0["total_study_tools"] == 0, f"Expected 0, got {stats_a_0['total_study_tools']}"
            assert stats_a_0["last_activity"] is None, f"Expected None, got {stats_a_0['last_activity']}"
            assert stats_a_0["recent_lectures"] == [], f"Expected [], got {stats_a_0['recent_lectures']}"
            print("[PASS] STEP 1: New user zero-state verified.")

            # STEP 2: VERIFY FIRST REAL LECTURE
            tid1 = str(uuid.uuid4())
            vid1 = "vid101"
            create_task(tid1, "pending", f"https://youtube.com/watch?v={vid1}", user_id=user_a["id"], title="Intro to Neural Networks")
            update_task(tid1, status="processing", video_id=vid1)
            stats_mid = get_user_dashboard_stats(user_a["id"])
            assert stats_mid["total_lectures"] == 0, "In-progress task should not count towards completed lectures"
            assert stats_mid["recent_lectures"] == []

            # Create full 6-tool study pack on disk
            t1_pack = {
                "notes": "# Notes",
                "topics": [{"title": "t1"}],
                "quiz": [{"q": 1}],
                "flashcards": [{"front": "f", "back": "b"}],
                "revision_plan": {"summary": "rev"},
                "interview_questions": [{"q": "iq"}],
            }
            with open(test_output_dir / f"{vid1}.json", "w", encoding="utf-8") as f:
                json.dump(t1_pack, f)
            pdf_1 = test_output_dir / f"{vid1}.pdf"
            pdf_1.write_bytes(b"%PDF-1.4 dummy")

            update_task(
                tid1,
                status="completed",
                video_id=vid1,
                pdf_path=str(pdf_1),
            )
            stats_a_1 = get_user_dashboard_stats(user_a["id"])
            assert stats_a_1["total_lectures"] == 1
            assert stats_a_1["total_study_tools"] == 6
            assert stats_a_1["last_activity"] is not None
            assert len(stats_a_1["recent_lectures"]) == 1
            assert stats_a_1["recent_lectures"][0]["title"] == "Intro to Neural Networks"
            assert stats_a_1["recent_lectures"][0]["has_pdf"] is True
            print("[PASS] STEP 2: First lecture completed & verified (6 study tools).")

            # STEP 3: VERIFY SECOND AND THIRD LECTURES
            tid2 = str(uuid.uuid4())
            vid2 = "vid102"
            create_task(tid2, "pending", f"https://youtube.com/watch?v={vid2}", user_id=user_a["id"], title="Convolutional Networks")
            # 2 study tools in pack
            with open(test_output_dir / f"{vid2}.json", "w", encoding="utf-8") as f:
                json.dump({"notes": "Notes", "quiz": [{"q": 1}]}, f)
            update_task(tid2, status="completed", video_id=vid2)
            stats_a_2 = get_user_dashboard_stats(user_a["id"])
            assert stats_a_2["total_lectures"] == 2
            assert stats_a_2["total_study_tools"] == 8  # 6 + 2
            assert stats_a_2["recent_lectures"][0]["title"] == "Convolutional Networks"

            tid3 = str(uuid.uuid4())
            vid3 = "vid103"
            create_task(tid3, "pending", f"https://youtube.com/watch?v={vid3}", user_id=user_a["id"], title="Transformers & Attention")
            # 2 study tools in pack
            with open(test_output_dir / f"{vid3}.json", "w", encoding="utf-8") as f:
                json.dump({"notes": "Notes", "flashcards": [{"front": "f"}]}, f)
            update_task(tid3, status="completed", video_id=vid3)
            stats_a_3 = get_user_dashboard_stats(user_a["id"])
            assert stats_a_3["total_lectures"] == 3
            assert stats_a_3["total_study_tools"] == 10 # 6 + 2 + 2
            assert stats_a_3["recent_lectures"][0]["title"] == "Transformers & Attention"
            print("[PASS] STEP 3: 2nd and 3rd lectures completed with dynamic study tool counts & ordering.")

            # STEP 4: VERIFY 6+ COMPLETED LECTURES VS 5 RECENT PREVIEWS
            for i in range(4, 7):
                tid = str(uuid.uuid4())
                vid = f"vid10{i}"
                create_task(tid, "pending", f"https://youtube.com/watch?v={vid}", user_id=user_a["id"], title=f"Lecture {i}")
                with open(test_output_dir / f"{vid}.json", "w", encoding="utf-8") as f:
                    json.dump({"notes": "Notes"}, f) # 1 study tool each
                update_task(tid, status="completed", video_id=vid)

            stats_a_6 = get_user_dashboard_stats(user_a["id"])
            assert stats_a_6["total_lectures"] == 6, f"Expected 6 total lectures, got {stats_a_6['total_lectures']}"
            assert len(stats_a_6["recent_lectures"]) == 5, f"Expected 5 recent previews, got {len(stats_a_6['recent_lectures'])}"
            assert stats_a_6["recent_lectures"][0]["title"] == "Lecture 6"
            assert stats_a_6["recent_lectures"][-1]["title"] == "Convolutional Networks"
            print("[PASS] STEP 4: 6 total lectures with 5 preview items verified (decoupled total vs preview).")

            # STEP 5 & 6: STUDY TOOL COUNTS & LAST ACTIVITY
            assert stats_a_6["total_study_tools"] == 13 # 6 + 2 + 2 + 1 + 1 + 1 = 13 (NOT 6*5=30 or 6*6=36)
            assert stats_a_6["last_activity"] is not None
            print("[PASS] STEP 5 & 6: Non-fixed multiplier (13 tools) and dynamic timestamp verified.")

            # STEP 7 & 8: USER ISOLATION
            user_b = create_user("fresh_user_b@lectra.ai", "Fresh User B", p_hash, salt)
            stats_b_0 = get_user_dashboard_stats(user_b["id"])
            assert stats_b_0["total_lectures"] == 0
            assert stats_b_0["recent_lectures"] == []

            tid_b1 = str(uuid.uuid4())
            vid_b1 = "vid_b1"
            create_task(tid_b1, "pending", f"https://youtube.com/watch?v={vid_b1}", user_id=user_b["id"], title="User B Operating Systems")
            with open(test_output_dir / f"{vid_b1}.json", "w", encoding="utf-8") as f:
                json.dump({"notes": "N", "quiz": [{"q": 1}], "flashcards": [{"front": "f"}]}, f)
            update_task(tid_b1, status="completed", video_id=vid_b1)

            stats_b_1 = get_user_dashboard_stats(user_b["id"])
            assert stats_b_1["total_lectures"] == 1
            assert stats_b_1["total_study_tools"] == 3
            assert stats_b_1["recent_lectures"][0]["title"] == "User B Operating Systems"

            # Re-verify User A
            stats_a_check = get_user_dashboard_stats(user_a["id"])
            assert stats_a_check["total_lectures"] == 6
            assert stats_a_check["total_study_tools"] == 13
            print("[PASS] STEP 7 & 8: Complete cross-user isolation verified.")

            # STEP 13 & 14: DEMO ACCOUNT & IDEMPOTENCE
            # Create sample json for the 4 demo lectures
            for lec in DEMO_SEEDED_LECTURES:
                with open(test_output_dir / f"{lec['video_id']}.json", "w", encoding="utf-8") as f:
                    json.dump({
                        "notes": "Demo Notes",
                        "topics": [{"title": "T"}],
                        "quiz": [{"q": 1}],
                        "flashcards": [{"front": "f"}],
                        "revision_plan": {"summary": "rev"},
                        "interview_questions": [{"q": "iq"}],
                    }, f)
                pdf_demo = test_output_dir / f"{lec['video_id']}.pdf"
                pdf_demo.write_bytes(b"%PDF-1.4 demo")

            demo_user = ensure_demo_user()
            demo_stats_1 = get_user_dashboard_stats(demo_user["id"])
            assert demo_stats_1["total_lectures"] == 4, f"Expected 4 demo lectures, got {demo_stats_1['total_lectures']}"
            assert demo_stats_1["total_study_tools"] == 24, f"Expected 24 tools (4*6), got {demo_stats_1['total_study_tools']}"
            assert len(demo_stats_1["recent_lectures"]) == 4

            # Multiple calls to ensure_demo_user()
            ensure_demo_user()
            ensure_demo_user()
            demo_stats_2 = get_user_dashboard_stats(demo_user["id"])
            assert demo_stats_2["total_lectures"] == 4
            assert demo_stats_2["total_study_tools"] == 24
            assert len(demo_stats_2["recent_lectures"]) == 4
            print("[PASS] STEP 13 & 14: Demo account curated content (4 lectures, 24 tools) and idempotence verified.")

            # STEP 15: DATABASE INTEGRITY
            with sqlite3.connect(test_db) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT COUNT(*) FROM tasks WHERE user_id IS NULL")
                null_owners = cursor.fetchone()[0]
                assert null_owners == 0, "No unowned tasks should exist"

                cursor.execute("SELECT COUNT(*) FROM tasks WHERE user_id = ?", (user_a["id"],))
                a_count = cursor.fetchone()[0]
                assert a_count == 6

                cursor.execute("SELECT COUNT(*) FROM tasks WHERE user_id = ?", (user_b["id"],))
                b_count = cursor.fetchone()[0]
                assert b_count == 1

                cursor.execute("SELECT COUNT(*) FROM tasks WHERE user_id = ?", (demo_user["id"],))
                demo_count = cursor.fetchone()[0]
                assert demo_count == 4
            print("[PASS] STEP 15: Database integrity and strict ownership verified.")

    finally:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)

    print("=== ALL END-TO-END VERIFICATION STEPS PASSED SUCCESSFULLY! ===")

if __name__ == "__main__":
    run_phase6_e2e_verification()
