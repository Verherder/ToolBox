import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import app
from textRecognition import VisitMetadata


class DocumentRenameTest(unittest.TestCase):
    def test_batch_skips_non_pdf_and_unrecognized_pdf(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            valid_pdf = root / "valid.pdf"
            invalid_pdf = root / "invalid.pdf"
            named_pdf = root / "20241209_天坛医院_风湿免疫科.pdf"
            text_file = root / "note.txt"
            valid_pdf.touch()
            invalid_pdf.touch()
            named_pdf.touch()
            text_file.touch()
            output_pdf = root / "20241209_天坛医院_风湿免疫科门诊.pdf"
            metadata = SimpleNamespace(
                visit_date="20241209",
                hospital="天坛医院",
                department="风湿免疫科门诊",
            )

            def recognize_files(paths):
                self.assertEqual(paths, [invalid_pdf, valid_pdf])
                return {
                    invalid_pdf: RuntimeError("未识别到就诊科室"),
                    valid_pdf: metadata,
                }

            with (
                patch.object(app, "_recognize_visit_metadata_batch_in_paddle", side_effect=recognize_files),
                patch.object(app, "_rename_medical_record_file_with_metadata", return_value=output_pdf),
            ):
                response = app.app.test_client().post(
                    "/api/rename-document",
                    json={"input_path": str(root)},
                    buffered=True,
                )

            events = [
                json.loads(part[5:])
                for part in response.data.decode().split("\n\n")
                if part.startswith("data:")
            ]
            result = events[-1]
            self.assertTrue(result["done"])
            self.assertNotIn("error", result)
            self.assertEqual(result["result"]["processed_count"], 1)
            self.assertEqual(result["result"]["failed_count"], 1)
            self.assertEqual(result["result"]["skipped_non_pdf_count"], 1)
            self.assertEqual(result["result"]["skipped_already_named_count"], 1)

    def test_detects_completed_medical_record_filename(self):
        self.assertTrue(app._has_medical_record_filename(Path("20241209_天坛医院_风湿免疫科.pdf")))
        self.assertTrue(app._has_medical_record_filename(Path("20241209_天坛医院_风湿免疫科_2.pdf")))
        self.assertTrue(app._has_medical_record_filename(Path("20241209_天坛医院_风湿免疫科_处方_3.pdf")))
        self.assertFalse(app._has_medical_record_filename(Path("2026-01-16_天坛医院_风湿免疫科_检验报告单.pdf")))
        self.assertTrue(app._has_medical_record_filename(Path("2026-08-20_天坛医院_风湿免疫科_检验申请报告单_2.pdf")))
        self.assertTrue(app._has_medical_record_filename(Path("2026-08-20_天坛医院_风湿免疫科_检查报告单.pdf")))
        self.assertTrue(app._has_medical_record_filename(Path("2026-01-16_天坛医院_风湿免疫科_检验报告单_甲功8项.pdf")))
        self.assertFalse(app._has_medical_record_filename(Path("2024-11-24_天坛医院_风湿免疫科门诊_检验报告单_4.pdf")))
        self.assertTrue(app._has_medical_record_filename(Path("2024-11-24_天坛医院_风湿免疫科门诊_检验报告单_甲功8项_4.pdf")))
        self.assertFalse(app._has_medical_record_filename(Path("2024-11-24_天坛医院_风湿免疫科门诊_检验报告单_检测结果_2.pdf")))
        self.assertFalse(app._has_medical_record_filename(Path("20241309_天坛医院_风湿免疫科.pdf")))
        self.assertFalse(app._has_medical_record_filename(Path("未命名.pdf")))

    def test_batch_recovers_from_native_ocr_crash(self):
        files = [Path("first.pdf"), Path("crash.pdf"), Path("last.pdf")]
        metadata = VisitMetadata("风湿免疫科", "9003325045", "20241209", "天坛医院")
        calls = [
            (-11, {files[0]: metadata}),
            (0, {files[1]: RuntimeError("未能识别就诊日期")}),
            (0, {files[2]: metadata}),
        ]

        with patch.object(app, "_run_visit_metadata_batch", side_effect=calls) as run_batch:
            results = app._recognize_visit_metadata_batch_in_paddle(files)

        self.assertIs(results[files[0]], metadata)
        self.assertIsInstance(results[files[1]], RuntimeError)
        self.assertIs(results[files[2]], metadata)
        self.assertEqual(run_batch.call_args_list[1].kwargs["pdf_max_dimension"], 1100)
        self.assertEqual(run_batch.call_args_list[2].args[0], [files[2]])
