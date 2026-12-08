"""
tests/test_exporter_csv_folders.py
==================================
Unit tests for nested CSV folder column selection and export path resolution.
"""

import os
import sys
import shutil
import tempfile
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core.utils import (
    read_csv_headers,
    read_links_csv,
    filter_valid_students,
    build_output_path,
)
from modules.file_exporter import FileExporter
from ui_qt.views.files_view import FilesView

app = QApplication.instance() or QApplication([])


class TestExporterCsvFolders(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.cred_path = os.path.join(self.temp_dir, "creds.txt")
        with open(self.cred_path, "w", encoding="utf-8") as f:
            f.write("username=admin\npassword=secret\nlogin_url=http://test.com\n")

        self.csv_path = os.path.join(self.temp_dir, "links_with_folders.csv")
        with open(self.csv_path, "w", encoding="utf-8") as f:
            f.write(
                "studentId,link,Campus,Program,Cohort\n"
                "1001,http://test.com/1001,Main Campus,Nursing,Fall 2026\n"
                "1002,http://test.com/1002,North:Branch,,Spring 2026\n"
            )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_read_csv_headers_and_preserve_columns(self):
        headers = read_csv_headers(self.csv_path, exclude_id_link=True)
        self.assertEqual(headers, ["Campus", "Program", "Cohort"])

        all_headers = read_csv_headers(self.csv_path, exclude_id_link=False)
        self.assertEqual(all_headers, ["studentId", "link", "Campus", "Program", "Cohort"])

        students = read_links_csv(self.csv_path)
        self.assertEqual(len(students), 2)
        self.assertEqual(students[0]["columns"]["Campus"], "Main Campus")
        self.assertEqual(students[0]["columns"]["Program"], "Nursing")

        valid = filter_valid_students(students)
        self.assertEqual(len(valid), 2)
        self.assertEqual(valid[1]["columns"]["Cohort"], "Spring 2026")

    def test_build_output_path_with_nested_csv_folders(self):
        out = build_output_path(
            template="{studentId}/{segment}/{category}",
            base_download_dir=self.temp_dir,
            student_id="1001",
            segment="Admissions",
            category="Transcript",
            filename="doc.pdf",
            csv_folders=["Main Campus", "Nursing", "Fall 2026"],
        )
        expected = os.path.join(
            self.temp_dir, "Main Campus", "Nursing", "Fall 2026", "1001", "Admissions", "Transcript"
        )
        self.assertEqual(out, expected)
        self.assertTrue(os.path.isdir(out))

    def test_build_output_path_with_explicit_folders_token(self):
        out = build_output_path(
            template="{studentId}/{folders}/{category}",
            base_download_dir=self.temp_dir,
            student_id="1002",
            segment="Admissions",
            category="ID",
            filename="id.png",
            csv_folders=["North:Branch", "", "Spring 2026"],
        )
        expected = os.path.join(
            self.temp_dir, "1002", "North_Branch", "Spring 2026", "ID"
        )
        self.assertEqual(out, expected)
        self.assertTrue(os.path.isdir(out))

    def test_resolve_student_csv_folders(self):
        student = {
            "studentId": "1001",
            "link": "http://test.com/1001",
            "columns": {"Campus": "Main", "Program": "Nursing", "Cohort": ""},
        }
        resolved = FileExporter._resolve_student_csv_folders(
            student, ["program", "Campus", "Cohort"]
        )
        self.assertEqual(resolved, ["Nursing", "Main"])

    def test_files_view_folder_column_selector_and_reordering(self):
        view = FilesView(default_mode="export")
        view._on_links_csv_selected(self.csv_path)

        self.assertEqual(view.list_folder_cols.count(), 3)
        self.assertEqual(view.get_selected_folder_columns(), [])

        # Check Campus and Cohort
        view.list_folder_cols.item(0).setCheckState(Qt.CheckState.Checked)  # Campus
        view.list_folder_cols.item(2).setCheckState(Qt.CheckState.Checked)  # Cohort
        self.assertEqual(view.get_selected_folder_columns(), ["Campus", "Cohort"])
        self.assertIn("{Campus}/{Cohort}", view.lbl_folder_preview.text())

        # Move Cohort up twice so nesting becomes Cohort -> Campus
        view.list_folder_cols.setCurrentRow(2)
        view._move_folder_col(-1)
        view._move_folder_col(-1)
        self.assertEqual(view.get_selected_folder_columns(), ["Cohort", "Campus"])
        self.assertIn("{Cohort}/{Campus}", view.lbl_folder_preview.text())

        view.cred_path = self.cred_path
        view.download_dir = self.temp_dir
        inputs = view.get_current_inputs()
        self.assertEqual(inputs["folder_columns"], ["Cohort", "Campus"])
        self.assertTrue(inputs["skip_template_subfolders"])

    def test_user_example_transcript_link_nested_slash_folder_and_filename(self):
        tsv_path = os.path.join(self.temp_dir, "transcripts.csv")
        with open(tsv_path, "w", encoding="utf-8") as f:
            f.write(
                "studentId\tTranscript Link\tfolder\tfileName\n"
                "102027\thttps://calinstitute.orbundsis.com/einstein-freshair/touch/admin_custom_transcript_print.jsp?transcripttype=14&studentid=4072329\tOC40/FLOR DANIELA ZAMARRON\tFLOR DANIELA ZAMARRON\n"
            )

        headers = read_csv_headers(tsv_path, exclude_id_link=True)
        self.assertEqual(headers, ["folder", "fileName"])

        students = read_links_csv(tsv_path)
        self.assertEqual(len(students), 1)
        self.assertEqual(students[0]["studentId"], "102027")
        self.assertIn("admin_custom_transcript_print.jsp", students[0]["link"])

        csv_folders = FileExporter._resolve_student_csv_folders(students[0], ["folder"])
        self.assertEqual(csv_folders, ["OC40", "FLOR DANIELA ZAMARRON"])

        # Direct CSV folder (template="") -> <temp_dir>/OC40/FLOR DANIELA ZAMARRON
        out = build_output_path(
            template="",
            base_download_dir=self.temp_dir,
            student_id="102027",
            segment="",
            category="",
            filename="Transcript.pdf",
            csv_folders=csv_folders,
        )
        self.assertEqual(out, os.path.join(self.temp_dir, "OC40", "FLOR DANIELA ZAMARRON"))
        self.assertTrue(os.path.isdir(out))

        # Filename override preserves extension
        cfg = {"_current_csv_filename": FileExporter._resolve_student_csv_value(students[0], "fileName")}
        self.assertEqual(
            FileExporter._apply_csv_filename_override(cfg, "Official Transcript.pdf"),
            "FLOR DANIELA ZAMARRON.pdf",
        )

        # UI selects folder & fileName
        view = FilesView(default_mode="export")
        view._on_links_csv_selected(tsv_path)
        view.list_folder_cols.item(0).setCheckState(Qt.CheckState.Checked)  # folder
        view.combo_filename_col.setCurrentText("fileName")
        self.assertEqual(view.get_selected_folder_columns(), ["folder"])
        self.assertEqual(view.get_selected_filename_column(), "fileName")
        self.assertIn("{folder}/{fileName}.<ext>", view.lbl_folder_preview.text())

    def test_execute_task_backend_passes_folder_columns(self):
        view = FilesView(default_mode="export")
        inputs = {
            "mode": "export",
            "cred_path": self.cred_path,
            "links_path": self.csv_path,
            "download_dir": self.temp_dir,
            "folder_template": "{studentId}/{segment}/{category}",
            "folder_columns": ["Campus", "Program"],
            "filename_column": "Cohort",
            "skip_template_subfolders": True,
            "n_workers": 1,
        }
        with patch.object(view.exporter, "run") as mock_run:
            view.execute_task_backend(inputs)
            mock_run.assert_called_once()
            self.assertEqual(mock_run.call_args.kwargs["folder_columns"], ["Campus", "Program"])
            self.assertEqual(mock_run.call_args.kwargs["filename_column"], "Cohort")
            self.assertTrue(mock_run.call_args.kwargs["skip_template_subfolders"])

        inputs["n_workers"] = 2
        with patch.object(view.exporter, "run_parallel") as mock_parallel:
            view.execute_task_backend(inputs)
            mock_parallel.assert_called_once()
            self.assertEqual(mock_parallel.call_args.kwargs["folder_columns"], ["Campus", "Program"])
            self.assertEqual(mock_parallel.call_args.kwargs["filename_column"], "Cohort")
            self.assertTrue(mock_parallel.call_args.kwargs["skip_template_subfolders"])

    def test_capture_direct_link_native_download_renames_into_target_dir(self):
        exporter = FileExporter()
        exporter._log = lambda lvl, msg: None
        exporter._on_progress = lambda d: None
        exporter._run_id = "test_direct"

        target_dir = os.path.join(self.temp_dir, "OC40", "FLOR DANIELA ZAMARRON")
        os.makedirs(target_dir, exist_ok=True)
        files_before = set(os.listdir(target_dir))

        # Simulate Chrome dropping a direct download into target_dir
        raw_download = os.path.join(target_dir, "admin_custom_transcript_print.pdf")
        with open(raw_download, "wb") as f:
            f.write(b"%PDF-1.4 fake transcript content")

        mock_driver = unittest.mock.MagicMock()
        mock_driver.current_url = "https://calinstitute.orbundsis.com/login.jsp"

        config = {"_current_csv_filename": "FLOR DANIELA ZAMARRON"}
        got = exporter._capture_direct_link_download(
            driver=mock_driver,
            config=config,
            student_id="102027",
            link="https://calinstitute.orbundsis.com/einstein-freshair/touch/admin_custom_transcript_print.jsp?studentid=4072329",
            target_dir=target_dir,
            download_dir_abs=self.temp_dir,
            files_before_nav=files_before,
            url_before_nav="https://calinstitute.orbundsis.com/login.jsp",
        )
        self.assertEqual(got, 1)
        expected_file = os.path.join(target_dir, "FLOR DANIELA ZAMARRON.pdf")
        self.assertTrue(os.path.isfile(expected_file))
        self.assertFalse(os.path.exists(raw_download))

    def test_capture_direct_link_returns_none_for_normal_html_page(self):
        exporter = FileExporter()
        exporter._log = lambda lvl, msg: None
        exporter._on_progress = lambda d: None

        target_dir = os.path.join(self.temp_dir, "1001")
        os.makedirs(target_dir, exist_ok=True)
        mock_driver = unittest.mock.MagicMock()
        mock_driver.current_url = "https://portal.example.com/students/1001"
        mock_driver.execute_script.return_value = "text/html"

        got = exporter._capture_direct_link_download(
            driver=mock_driver,
            config={},
            student_id="1001",
            link="https://portal.example.com/students/1001",
            target_dir=target_dir,
            download_dir_abs=self.temp_dir,
            files_before_nav=set(),
            url_before_nav="https://portal.example.com/login",
        )
        self.assertIsNone(got)

    def test_try_fetch_direct_link_binds_each_student_to_own_folder_and_filename(self):
        import base64, json
        exporter = FileExporter()
        exporter._log = lambda lvl, msg: None
        exporter._on_progress = lambda d: None
        exporter._run_id = "test_fetch_direct"

        pdf_b64_1 = base64.b64encode(b"%PDF-1.4 student-102027").decode("ascii")
        pdf_b64_2 = base64.b64encode(b"%PDF-1.4 student-102054").decode("ascii")

        mock_driver = unittest.mock.MagicMock()
        mock_driver.execute_async_script.side_effect = [
            json.dumps({
                "dataUrl": f"data:application/pdf;base64,{pdf_b64_1}",
                "contentType": "application/pdf",
                "disposition": 'attachment; filename="admin_custom_transcript_print.pdf"',
            }),
            json.dumps({
                "dataUrl": f"data:application/pdf;base64,{pdf_b64_2}",
                "contentType": "application/pdf",
                "disposition": 'attachment; filename="admin_custom_transcript_print.pdf"',
            }),
            "HTML_PAGE",
        ]

        dir1 = os.path.join(self.temp_dir, "OC40", "FLOR DANIELA ZAMARRON")
        dir2 = os.path.join(self.temp_dir, "OC 47", "ALEIA ALEXANDRA MENDOZA")

        got1 = exporter._try_fetch_direct_link(
            mock_driver, {"_current_csv_filename": "FLOR DANIELA ZAMARRON"},
            "102027", "https://calinstitute.orbundsis.com/print?id=1", dir1, self.temp_dir,
        )
        got2 = exporter._try_fetch_direct_link(
            mock_driver, {"_current_csv_filename": "ALEIA ALEXANDRA MENDOZA"},
            "102054", "https://calinstitute.orbundsis.com/print?id=2", dir2, self.temp_dir,
        )
        got_html = exporter._try_fetch_direct_link(
            mock_driver, {}, "1001", "https://calinstitute.orbundsis.com/profile", dir1, self.temp_dir,
        )

        self.assertEqual(got1, 1)
        self.assertEqual(got2, 1)
        self.assertIsNone(got_html)
        with open(os.path.join(dir1, "FLOR DANIELA ZAMARRON.pdf"), "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 student-102027")
        with open(os.path.join(dir2, "ALEIA ALEXANDRA MENDOZA.pdf"), "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 student-102054")

    def test_broken_downloads_cleanup_and_rename_retry(self):
        exporter = FileExporter()
        exporter._log = lambda lvl, msg: None

        target_dir = os.path.join(self.temp_dir, "OC40", "STUDENT")
        os.makedirs(target_dir, exist_ok=True)
        files_before = set(os.listdir(target_dir))

        # Drop a real PDF plus broken Chrome artifacts
        pdf_path = os.path.join(target_dir, "raw_transcript.pdf")
        htm_path = os.path.join(target_dir, "downloads.htm")
        htm_dup_path = os.path.join(target_dir, "downloads (1).html")
        cr_path = os.path.join(target_dir, "Unconfirmed 12345.crdownload")
        with open(pdf_path, "wb") as f:
            f.write(b"%PDF-1.4 real content")
        for junk in (htm_path, htm_dup_path, cr_path):
            with open(junk, "wb") as f:
                f.write(b"junk")

        real_rename = os.rename
        attempts = {"count": 0}

        def flaky_rename(src, dst):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise PermissionError("WinError 32: simulated AV lock")
            return real_rename(src, dst)

        with patch("modules.file_exporter.os.rename", side_effect=flaky_rename), \
             patch("modules.file_exporter.wait_for_downloads_to_finish"), \
             patch("modules.file_exporter.time.sleep"):
            res = exporter._resolve_native_download(target_dir, "FLOR DANIELA ZAMARRON", files_before)

        self.assertEqual(res, "downloaded")
        self.assertEqual(attempts["count"], 2)
        self.assertTrue(os.path.isfile(os.path.join(target_dir, "FLOR DANIELA ZAMARRON.pdf")))
        self.assertFalse(os.path.exists(htm_path))
        self.assertFalse(os.path.exists(htm_dup_path))
        self.assertFalse(os.path.exists(cr_path))

        # Verify recursive cleanup removes leftover artifacts but keeps real PDF
        leftover_tmp = os.path.join(target_dir, "partial.crdownload")
        with open(leftover_tmp, "wb") as f:
            f.write(b"partial")
        removed = FileExporter._cleanup_broken_downloads(self.temp_dir)
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(leftover_tmp))
        self.assertTrue(os.path.isfile(os.path.join(target_dir, "FLOR DANIELA ZAMARRON.pdf")))

    def test_delayed_jsp_redirect_with_url_change_and_downloads_htm_gets_renamed(self):
        exporter = FileExporter()
        exporter._log = lambda lvl, msg: None
        exporter._on_progress = lambda d: None
        exporter._run_id = "test_delayed_jsp"

        target_dir = os.path.join(self.temp_dir, "HAW 2", "BRANDOM MOYA LOPEZ")
        os.makedirs(target_dir, exist_ok=True)
        files_before = set(os.listdir(target_dir))

        jsp_url = "https://calinstitute.orbundsis.com/einstein-freshair/touch/admin_custom_transcript_print.jsp?studentid=4099999"
        mock_driver = unittest.mock.MagicMock()
        mock_driver.current_url = jsp_url  # URL changed from login page to JSP page!

        # Simulate: first poll finds downloads.htm, second poll drops admin_print_transcript14.pdf
        sleep_calls = {"n": 0}

        def fake_sleep(_sec):
            sleep_calls["n"] += 1
            if sleep_calls["n"] == 1:
                with open(os.path.join(target_dir, "downloads.htm"), "wb") as f:
                    f.write(b"<html>error</html>")
            elif sleep_calls["n"] == 2:
                with open(os.path.join(target_dir, "admin_print_transcript14.pdf"), "wb") as f:
                    f.write(b"%PDF-1.4 brandom transcript")

        with patch("modules.file_exporter.time.sleep", side_effect=fake_sleep), \
             patch("modules.file_exporter.wait_for_downloads_to_finish"):
            got = exporter._capture_direct_link_download(
                driver=mock_driver,
                config={"_current_csv_filename": "BRANDOM MOYA LOPEZ"},
                student_id="200987",
                link=jsp_url,
                target_dir=target_dir,
                download_dir_abs=self.temp_dir,
                files_before_nav=files_before,
                url_before_nav="https://calinstitute.orbundsis.com/login.jsp",
            )

        self.assertEqual(got, 1)
        self.assertTrue(os.path.isfile(os.path.join(target_dir, "BRANDOM MOYA LOPEZ.pdf")))
        self.assertFalse(os.path.exists(os.path.join(target_dir, "admin_print_transcript14.pdf")))
        self.assertFalse(os.path.exists(os.path.join(target_dir, "downloads.htm")))


if __name__ == "__main__":
    unittest.main()
