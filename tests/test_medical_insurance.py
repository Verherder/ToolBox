import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from pdf2png_MedicalInsurance import MedicalInsuranceInvoiceDeal, _COMPLETED_INVOICE_FILENAME


class MedicalInsuranceTest(unittest.TestCase):
    def setUp(self):
        self.dealer = MedicalInsuranceInvoiceDeal(
            pdf_dir="/tmp/medical-insurance-pdf",
            pic_dir="/tmp/medical-insurance-png",
        )

    def test_uses_configured_hospital_mapping(self):
        texts = [
            "门诊号：9003325045",
            "就诊日期：2025-12-29",
            "医保统筹基金支付：100",
            "其他支付：10",
            "个人账户支付：50",
            "个人现金支付：20",
        ]
        with patch(
            "pdf2png_MedicalInsurance.recognize_image",
            return_value=SimpleNamespace(texts=texts),
        ):
            result = self.dealer.get_and_match_text(np.zeros((10, 10, 3), dtype=np.uint8))
        self.assertEqual(result[1], "天坛医院")

    def test_does_not_fallback_to_unconfigured_hospital(self):
        texts = [
            "门诊号：9999999999",
            "就诊日期：2025-12-29",
            "医保统筹基金支付：100",
            "其他支付：10",
            "个人账户支付：50",
            "个人现金支付：20",
        ]
        with patch(
            "pdf2png_MedicalInsurance.recognize_image",
            return_value=SimpleNamespace(texts=texts),
        ):
            with self.assertRaises(ValueError):
                self.dealer.get_and_match_text(np.zeros((10, 10, 3), dtype=np.uint8))

    def test_invoice_filename_with_trailing_underscore_is_incomplete(self):
        self.assertTrue(_COMPLETED_INVOICE_FILENAME.fullmatch("2025-12-29_天坛医院_585.16_179.59"))
        self.assertIsNone(_COMPLETED_INVOICE_FILENAME.fullmatch("2025-12-29_天坛医院_585.16_179.59_"))

    def test_appends_department_from_matching_medical_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record_dir = root / "病历" / "子目录"
            record_dir.mkdir(parents=True)
            (record_dir / "2025-12-29_天坛医院_风湿免疫科门诊.pdf").touch()
            dealer = MedicalInsuranceInvoiceDeal(
                root_dir=str(root),
                pdf_dir=str(root / "Medical_Insurance_PDF"),
                pic_dir=str(root / "Medical_Insurance_PNG"),
            )
            with patch.object(
                dealer,
                "get_and_match_text",
                return_value=("20251229", "天坛医院", 585.16, 179.59),
            ):
                self.assertEqual(
                    dealer.build_new_name(np.zeros((10, 10, 3), dtype=np.uint8)),
                    "2025-12-29_天坛医院_585.16_179.59_风湿免疫科门诊",
                )


if __name__ == "__main__":
    unittest.main()
