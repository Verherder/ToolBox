import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from textRecognition import (
    DocumentMetadata,
    OUTPATIENT_HOSPITALS,
    TextRecognitionError,
    extract_document_metadata,
    extract_visit_metadata,
    extract_prescription_metadata,
    extract_application_metadata,
    extract_laboratory_report_metadata,
    extract_examination_report_metadata,
    output_path_for_document,
    output_path_for_medical_record,
)


class TextRecognitionTest(unittest.TestCase):
    def test_loads_outpatient_hospital_mapping_from_config(self):
        self.assertEqual(OUTPATIENT_HOSPITALS["9003325045"], "天坛医院")

    def test_extracts_title_and_date_from_document_text(self):
        metadata = extract_document_metadata(["北京市示例单位", "关于开展文档归档工作的通知", "2026年8月1813:13"])
        self.assertEqual(metadata.title, "关于开展文档归档工作的通知")
        self.assertEqual(metadata.document_date, "20260818")

    def test_extracts_friendship_hospital_record_with_id_on_next_line(self):
        metadata = extract_visit_metadata([
            "首都医科大学附属北京友谊医院(西城院区)",
            "门诊病历",
            "ID号：",
            "50973757",
            "就诊科室：消化门诊",
            "就诊日期：2026-07-17",
        ])
        self.assertEqual(metadata.outpatient_number, "50973757")
        self.assertEqual(metadata.hospital, "友谊医院")
        self.assertEqual(metadata.department, "消化门诊")
        self.assertEqual(metadata.visit_date, "20260717")

    def test_extracts_friendship_hospital_record_with_inline_patient_id(self):
        metadata = extract_visit_metadata([
            "首都医科大学附属北京友谊医院(西城院区)",
            "患者ID号：50973757",
            "就诊科室：麻醉评估门诊",
            "就诊日期：2026年7月13日",
        ])
        self.assertEqual(metadata.outpatient_number, "50973757")
        self.assertEqual(metadata.hospital, "友谊医院")
        self.assertEqual(metadata.department, "麻醉评估门诊")

    def test_recovers_friendship_id_from_scrambled_table_ocr_order(self):
        metadata = extract_visit_metadata([
            "首都医科大学附属北京友谊医院(西城院区)",
            "ID号：",
            "姓名：郑家明",
            "50973757",
            "就诊科室：消化门诊",
            "就诊日期：2026-07-17",
        ])
        self.assertEqual(metadata.outpatient_number, "50973757")
        self.assertEqual(metadata.hospital, "友谊医院")

    def test_requires_both_title_and_date_for_document_profile(self):
        with self.assertRaises(TextRecognitionError):
            extract_document_metadata(["关于开展文档归档工作的通知"])

    def test_output_paths_are_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.pdf"
            source.touch()
            document_path = output_path_for_document(source, DocumentMetadata("关于/测试:文档", "20260818"))
            self.assertEqual(document_path.name, "2026-08-18_关于_测试_文档.pdf")
            visit = extract_visit_metadata(["就诊科室：风湿免疫科门诊", "门诊号：9003325045", "就诊日期:2024-12-0913:13"])
            medical_path = output_path_for_medical_record(source, visit)
            self.assertEqual(medical_path.name, "2024-12-09_天坛医院_风湿免疫科门诊.pdf")

    def test_extracts_medical_insurance_prescription(self):
        texts = [
            "北京市医疗保险处方",
            "就诊科室",
            "风湿免疫科门诊",
            "就诊卡号：9003325045",
            "2024年12月9日",
        ]
        metadata = extract_prescription_metadata(texts)
        self.assertEqual(metadata.department, "风湿免疫科门诊")
        self.assertEqual(metadata.outpatient_number, "9003325045")
        self.assertEqual(metadata.visit_date, "20241209")
        self.assertEqual(metadata.hospital, "天坛医院")
        self.assertEqual(metadata.document_type, "prescription")
        self.assertEqual(extract_visit_metadata(texts).document_type, "prescription")

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "处方.pdf"
            source.touch()
            output = output_path_for_medical_record(source, metadata)
            self.assertEqual(output.name, "2024-12-09_天坛医院_风湿免疫科门诊_处方.pdf")

    def test_extracts_examination_request_with_inferred_print_year(self):
        texts = [
            "北京天坛医院检查申请单",
            "科别：风湿免疫科门诊",
            "门诊号：9003325045",
            "申请日期：2024年12月8日",
            "打印时间：12月9日 10:35",
        ]
        metadata = extract_application_metadata(texts)
        self.assertEqual(metadata.department, "风湿免疫科门诊")
        self.assertEqual(metadata.outpatient_number, "9003325045")
        self.assertEqual(metadata.visit_date, "20241209")
        self.assertEqual(metadata.hospital, "天坛医院")
        self.assertEqual(metadata.document_type, "examination-request")
        self.assertEqual(extract_visit_metadata(texts), metadata)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "检查.pdf"
            source.touch()
            output = output_path_for_medical_record(source, metadata)
            self.assertEqual(output.name, "2024-12-09_天坛医院_风湿免疫科门诊_检查申请单.pdf")

    def test_extracts_laboratory_request_with_complete_print_date(self):
        texts = [
            "检验申请报告单",
            "科别",
            "风湿免疫科门诊",
            "门诊号：9003325045",
            "打印时间：2025年1月16日 08:20",
        ]
        metadata = extract_application_metadata(texts)
        self.assertEqual(metadata.visit_date, "20250116")
        self.assertEqual(metadata.document_type, "laboratory-request")

    def test_recovers_obscured_unlabeled_print_date(self):
        texts = [
            "北京天坛医院检验申请报告单",
            "科别：风湿免疫科门诊",
            "门诊号：9003325045",
            "申请报告单号：202600158902",
            "采集地点：出报告时间以检验科核收时间为准i年8月20日",
            "采样时间：2025年12月29日",
        ]
        metadata = extract_application_metadata(texts)
        self.assertEqual(metadata.visit_date, "20260820")

    def test_extracts_laboratory_report(self):
        texts = [
            "北京天坛医院检验报告单",
            "检验类型：甲功8项",
            "科别：风湿免疫科门诊",
            "住院/门诊号：9003325045",
            "报告时间：2026-01-16 11:33",
        ]
        metadata = extract_laboratory_report_metadata(texts)
        self.assertEqual(metadata.hospital, "天坛医院")
        self.assertEqual(metadata.department, "风湿免疫科门诊")
        self.assertEqual(metadata.outpatient_number, "9003325045")
        self.assertEqual(metadata.visit_date, "20260116")
        self.assertEqual(metadata.document_type, "laboratory-report")
        self.assertEqual(metadata.test_type, "甲功8项")
        self.assertEqual(extract_visit_metadata(texts), metadata)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "报告.pdf"
            source.touch()
            output = output_path_for_medical_record(source, metadata)
            self.assertEqual(output.name, "2026-01-16_天坛医院_风湿免疫科门诊_检验报告单_甲功8项.pdf")

    def test_extracts_laboratory_type_from_upper_right_region(self):
        texts = [
            "北京天坛医院检验报告单",
            "检测结果",
            "甲功8项",
            "科别：风湿免疫科门诊",
            "住院/门诊号：9003325045",
            "报告时间：2026-01-16 11:33",
        ]
        text_items = [
            ("北京天坛医院检验报告单", (20, 20, 300, 60)),
            ("检测结果", (700, 650, 820, 690)),
            ("甲功8项", (700, 120, 790, 155)),
        ]
        metadata = extract_laboratory_report_metadata(
            texts,
            text_items=text_items,
            image_size=(1000, 1600),
        )
        self.assertEqual(metadata.test_type, "甲功8项")

    def test_extracts_laboratory_types_without_digits(self):
        for test_type in ("A-TSHR", "血常规+血型", "凝血六项", "血常规"):
            texts = [
                "北京天坛医院检验报告单",
                "检测结果",
                test_type,
                "科别：风湿免疫科门诊",
                "住院/门诊号：9003325045",
                "报告时间：2026-01-16 11:33",
            ]
            metadata = extract_laboratory_report_metadata(
                texts,
                text_items=[(test_type, (700, 120, 800, 155))],
                image_size=(1000, 1600),
            )
            self.assertEqual(metadata.test_type, test_type)

    def test_extracts_known_laboratory_type_without_coordinates(self):
        for test_type in ("日间术前5项", "甲功8项", "A-TSHR", "血常规+血型", "凝血六项", "血常规"):
            texts = [
                "北京天坛医院检验报告单",
                test_type,
                "科别：风湿免疫科门诊",
                "住院/门诊号：9003325045",
                "报告时间：2026-01-16 11:33",
            ]
            metadata = extract_laboratory_report_metadata(texts)
            self.assertEqual(metadata.test_type, test_type)

    def test_extracts_split_laboratory_report_time(self):
        texts = [
            "北京天坛医院检验报告单",
            "检验类型：甲功8项",
            "科别：风湿免疫科门诊",
            "住院/门诊号：9003325045",
            "采样时间：2026-01-16 08:21",
            "报告时间.",
            "SAMPLE TIME:",
            "REPORT DATE:",
            "2026-01-16 11:33",
        ]
        metadata = extract_laboratory_report_metadata(texts)
        self.assertEqual(metadata.visit_date, "20260116")

    def test_extracts_examination_report(self):
        texts = [
            "北京天坛医院检查报告单",
            "门诊号：9003325045",
            "送检科室：风湿免疫科门诊",
            "收到日期：2026-08-20",
        ]
        metadata = extract_examination_report_metadata(texts)
        self.assertEqual(metadata.hospital, "天坛医院")
        self.assertEqual(metadata.department, "风湿免疫科门诊")
        self.assertEqual(metadata.outpatient_number, "9003325045")
        self.assertEqual(metadata.visit_date, "20260820")
        self.assertEqual(metadata.document_type, "examination-report")
        self.assertEqual(extract_visit_metadata(texts), metadata)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "检查报告.pdf"
            source.touch()
            output = output_path_for_medical_record(source, metadata)
            self.assertEqual(output.name, "2026-08-20_天坛医院_风湿免疫科门诊_检查报告单.pdf")
