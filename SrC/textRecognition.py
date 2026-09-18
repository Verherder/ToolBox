from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from toolboxLogger import get_logger


logger = get_logger("text_recognition")


PROFILE_GENERAL = "general"
PROFILE_DOCUMENT = "document"
PROFILE_MEDICAL_INVOICE = "medical-invoice"
PROFILE_MEDICAL_RECORD = "medical-record"
PROFILE_MEDICAL_PRESCRIPTION = "medical-prescription"
PROFILE_MEDICAL_APPLICATION = "medical-application"
PROFILE_MEDICAL_LAB_REPORT = "medical-lab-report"
PROFILE_MEDICAL_EXAM_REPORT = "medical-examination-report"
PROFILE_LABELS = {
    PROFILE_GENERAL: "通用文字识别",
    PROFILE_DOCUMENT: "文档标题与日期",
    PROFILE_MEDICAL_INVOICE: "医保发票字段",
    PROFILE_MEDICAL_RECORD: "医疗文档（自动识别病历、处方和申请单）",
    PROFILE_MEDICAL_PRESCRIPTION: "医疗保险处方",
    PROFILE_MEDICAL_APPLICATION: "检查/检验申请单",
    PROFILE_MEDICAL_LAB_REPORT: "检验报告单",
    PROFILE_MEDICAL_EXAM_REPORT: "检查报告单",
}
HOSPITAL_MAPPING_CONFIG = Path(__file__).with_name("config") / "hospital_mappings.json"
PADDLE_MODEL_ROOT = Path(os.environ.get(
    "TOOLBOX_PADDLE_MODEL_DIR",
    "~/.paddlex/official_models",
)).expanduser()
PADDLE_DET_MODEL = PADDLE_MODEL_ROOT / "PP-OCRv5_server_det"
PADDLE_REC_MODEL = PADDLE_MODEL_ROOT / "PP-OCRv5_server_rec"
_INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_DATE_PATTERNS = (
    re.compile(r"(?<!\d)((?:19|20)\d{2})\s*(?:年|[./-])\s*(0?[1-9]|1[0-2])\s*(?:月|[./-])\s*(0?[1-9]|[12]\d|3[01])(?=\D|$|(?:[01]\d|2[0-3])(?::?\d{2})?(?:\D|$))\s*日?"),
    re.compile(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})(?!\d)"),
)
_MONTH_DAY_PATTERN = re.compile(
    r"(?<!\d)(1[0-2]|0?[1-9])\s*(?:月|[./-])\s*(3[01]|[12]\d|0?[1-9])\s*日?(?=\D|$)"
)
_TITLE_KEYWORDS = ("关于", "通知", "报告", "合同", "协议", "申请", "证明", "决定", "办法", "公告", "函", "纪要", "请示", "条例", "意见")
_TITLE_EXCLUSIONS = ("第", "页", "附件", "编号", "电话", "地址", "年月日")


class TextRecognitionError(RuntimeError):
    """Raised when text recognition or profile-specific extraction fails."""


def _normalize_identifier(value: str) -> str:
    return re.sub(r"[\s\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", value).lower()


def _load_outpatient_hospitals() -> dict[str, str]:
    try:
        config = json.loads(HOSPITAL_MAPPING_CONFIG.read_text(encoding="utf-8"))
        mappings = config["outpatient_hospitals"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"无法读取医院映射配置: {HOSPITAL_MAPPING_CONFIG}") from exc
    if not isinstance(mappings, dict) or not all(isinstance(number, str) and isinstance(hospital, str) for number, hospital in mappings.items()):
        raise RuntimeError(f"医院映射配置格式无效: {HOSPITAL_MAPPING_CONFIG}")
    return {_normalize_identifier(number): hospital for number, hospital in mappings.items()}


OUTPATIENT_HOSPITALS = _load_outpatient_hospitals()


@dataclass(frozen=True)
class DocumentMetadata:
    title: str
    document_date: str


@dataclass(frozen=True)
class VisitMetadata:
    department: str
    outpatient_number: str
    visit_date: str
    hospital: str
    document_type: str = "medical-record"
    test_type: str = ""


@dataclass(frozen=True)
class RecognitionResult:
    profile: str
    texts: list[str]
    document_metadata: DocumentMetadata | None = None
    visit_metadata: VisitMetadata | None = None

    @property
    def content(self) -> str:
        return "\n".join(self.texts)


def validate_profile(profile: str) -> str:
    normalized = (profile or PROFILE_GENERAL).strip().lower()
    if normalized not in PROFILE_LABELS:
        raise ValueError(f"未知识别配置: {profile}")
    return normalized


@lru_cache(maxsize=1)
def _get_ocr():
    # PaddleX 默认优先检查 Hugging Face；ToolBox 使用百度 BOS 国内模型源。
    os.environ.setdefault("PADDLE_PDX_MODEL_SOURCE", "BOS")
    try:
        from paddleocr import PaddleOCR
    except ModuleNotFoundError as exc:
        raise RuntimeError("缺少 PaddleOCR 依赖，请先按 environment.yml 安装环境") from exc

    model_dirs = (PADDLE_DET_MODEL, PADDLE_REC_MODEL)
    missing_models = [str(path) for path in model_dirs if not path.is_dir()]
    if missing_models:
        raise RuntimeError(
            "离线 OCR 模型不完整，缺少: "
            + ", ".join(missing_models)
            + "。请先在可联网环境下载模型，或设置 TOOLBOX_PADDLE_MODEL_DIR 指向本地模型目录"
        )

    return PaddleOCR(
        text_detection_model_dir=str(PADDLE_DET_MODEL),
        text_recognition_model_dir=str(PADDLE_REC_MODEL),
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        use_tensorrt=False,
        enable_mkldnn=False,
        cpu_threads=8,
    )


def _recognize_text_items(image: np.ndarray) -> list[tuple[str, tuple[float, float, float, float] | None]]:
    result = _get_ocr().predict(image)
    if not result:
        return []
    item = result[0]
    try:
        raw_texts = item["rec_texts"]
    except (IndexError, KeyError, TypeError) as exc:
        raise TextRecognitionError("OCR 未返回可读取的文字结果") from exc
    raw_boxes = item.get("rec_boxes")
    if raw_boxes is None:
        raw_boxes = item.get("rec_polys")
    text_items = []
    for index, text in enumerate(raw_texts):
        normalized = str(text).strip()
        if not normalized:
            continue
        box = None
        if raw_boxes is not None and index < len(raw_boxes):
            points = np.asarray(raw_boxes[index]).reshape(-1, 2)
            if points.size:
                box = (
                    float(points[:, 0].min()),
                    float(points[:, 1].min()),
                    float(points[:, 0].max()),
                    float(points[:, 1].max()),
                )
        text_items.append((normalized, box))
    return text_items


def _recognize_texts(image: np.ndarray) -> list[str]:
    return [text for text, _ in _recognize_text_items(image)]


def _extract_date(texts: list[str]) -> str | None:
    for text in texts:
        compact = re.sub(r"\s+", "", text)
        for pattern in _DATE_PATTERNS:
            match = pattern.search(compact)
            if match:
                try:
                    return date(*(int(part) for part in match.groups())).strftime("%Y%m%d")
                except ValueError:
                    pass
    return None


def _extract_all_dates(texts: list[str]) -> list[str]:
    dates = []
    for text in texts:
        extracted = _extract_date([text])
        if extracted and extracted not in dates:
            dates.append(extracted)
    return dates


def _extract_title(texts: list[str]) -> str | None:
    candidates = []
    for index, text in enumerate(texts):
        normalized = re.sub(r"\s+", "", text)
        if len(normalized) < 2 or len(normalized) > 80 or _extract_date([normalized]) or normalized.isdigit():
            continue
        if any(exclusion in normalized for exclusion in _TITLE_EXCLUSIONS):
            continue
        candidates.append((index, normalized))
    if not candidates:
        return None
    keyword_candidates = [item for item in candidates if any(keyword in item[1] for keyword in _TITLE_KEYWORDS)]
    return (keyword_candidates or candidates)[0][1]


def extract_document_metadata(texts: list[str]) -> DocumentMetadata:
    title, document_date = _extract_title(texts), _extract_date(texts)
    missing = (["标题"] if not title else []) + (["日期"] if not document_date else [])
    if missing:
        raise TextRecognitionError(f"未能从文档中识别{'、'.join(missing)}，无法按标题和日期命名")
    return DocumentMetadata(title, document_date)


def _extract_labeled_value(texts: list[str], labels: tuple[str, ...]) -> str | None:
    label_expression = "|".join(
        re.escape(label) for label in sorted(labels, key=len, reverse=True)
    )
    pattern = re.compile(rf"(?:{label_expression})\s*[：:]?\s*(.*)")
    for index, text in enumerate(texts):
        match = pattern.search(text)
        if match:
            value = re.sub(r"\s+", "", match.group(1)).strip("：:")
            value = re.split(
                r"(?:住院号/门诊号|住院/门诊号|就诊卡号码|就诊卡号|医疗卡号|患者ID号|患者ID|ID号码|ID号|就诊科室|就诊科|科室|科别|门诊号码|门诊号|就诊日期|就诊时间|打印时间|打印日期|报告时间|检验类型|检验项目|项目名称|检查类型)\s*[：:]?",
                value,
                maxsplit=1,
            )[0]
            if value:
                return value
            if index + 1 < len(texts):
                next_value = re.sub(r"\s+", "", texts[index + 1]).strip("：:")
                if next_value and not re.fullmatch(rf"(?:{label_expression})", next_value):
                    return next_value
    return None


def _resolve_hospital(identifier: str | None, identifier_label: str) -> tuple[str | None, list[str]]:
    hospital = OUTPATIENT_HOSPITALS.get(_normalize_identifier(identifier)) if identifier else None
    missing = [] if identifier else [identifier_label]
    if identifier and not hospital:
        missing.append(f"{identifier_label} {identifier} 对应的医院映射")
    return hospital, missing


def _find_configured_identifier(texts: list[str]) -> str | None:
    content = _normalize_identifier("".join(texts))
    return next(
        (identifier for identifier in sorted(OUTPATIENT_HOSPITALS, key=len, reverse=True) if identifier in content),
        None,
    )


def _recognize_hospital_name(texts: list[str]) -> str | None:
    content = re.sub(r"\s+", "", "".join(texts))
    for hospital in sorted(set(OUTPATIENT_HOSPITALS.values()), key=len, reverse=True):
        if hospital in content:
            return hospital
    return None


def extract_prescription_metadata(texts: list[str], require_marker: bool = True) -> VisitMetadata:
    compact_texts = [re.sub(r"\s+", "", text) for text in texts]
    if require_marker and not any("医疗保险处方" in text for text in compact_texts):
        raise TextRecognitionError("未识别到医疗保险处方标识")
    department = _extract_labeled_value(texts, ("就诊科室", "就诊科", "科室"))
    card_number = _extract_labeled_value(texts, ("就诊卡号", "就诊卡号码", "医疗卡号"))
    if card_number:
        card_match = re.search(r"[A-Za-z0-9]+", card_number)
        card_number = card_match.group(0) if card_match else card_number
    visit_date = _extract_date(texts)
    hospital, missing = _resolve_hospital(card_number, "就诊卡号")
    missing = ([] if department else ["就诊科室"]) + missing + ([] if visit_date else ["就诊日期"])
    if missing:
        raise TextRecognitionError(f"未能识别{'、'.join(missing)}，无法按处方信息命名")
    return VisitMetadata(department, card_number, visit_date, hospital, "prescription")


def _infer_document_year(texts: list[str], reference_year: int | None = None) -> int | None:
    if reference_year and 1900 <= reference_year <= 2100:
        return reference_year
    for text in texts:
        if "申请报告单号" in text or "申请单号" in text:
            year_match = re.search(r"(?<!\d)((?:19|20)\d{2})\d{4,}", text)
            if year_match:
                return int(year_match.group(1))
    priority_labels = ("申请日期", "就诊日期", "开单时间", "检查日期", "检验日期", "采样时间")
    prioritized = [text for text in texts if any(label in text for label in priority_labels)]
    for candidates in (prioritized, texts):
        inferred_date = _extract_date(candidates)
        if inferred_date:
            return int(inferred_date[:4])
    return None


def _extract_print_date(texts: list[str], reference_year: int | None = None) -> str | None:
    print_time = _extract_labeled_value(texts, ("打印时间", "打印日期"))
    complete_date = _extract_date([print_time]) if print_time else None
    if complete_date:
        return complete_date
    partial_candidates = [print_time] if print_time else []
    partial_candidates.extend(
        text for text in texts
        if any(marker in text for marker in ("打印", "报告时间", "为准"))
    )
    month_day = next(
        (match for text in partial_candidates if text for match in [_MONTH_DAY_PATTERN.search(text)] if match),
        None,
    )
    inferred_year = _infer_document_year(texts, reference_year)
    if not month_day or not inferred_year:
        return None
    try:
        return date(inferred_year, int(month_day.group(1)), int(month_day.group(2))).strftime("%Y%m%d")
    except ValueError:
        return None


def extract_application_metadata(
    texts: list[str],
    require_marker: bool = True,
    reference_year: int | None = None,
) -> VisitMetadata:
    compact_texts = [re.sub(r"\s+", "", text) for text in texts]
    is_laboratory = any("检验申请报告单" in text for text in compact_texts)
    is_examination = any("检查申请单" in text for text in compact_texts)
    if require_marker and not (is_laboratory or is_examination):
        raise TextRecognitionError("未识别到检查申请单或检验申请报告单标识")
    department = _extract_labeled_value(texts, ("科别", "就诊科室", "就诊科", "科室"))
    outpatient_number = _extract_labeled_value(texts, ("门诊号码", "门诊号"))
    if outpatient_number:
        number_match = re.search(r"[A-Za-z0-9]+", outpatient_number)
        outpatient_number = number_match.group(0) if number_match else outpatient_number
    print_date = _extract_print_date(texts, reference_year)
    hospital, missing = _resolve_hospital(outpatient_number, "门诊号")
    missing = ([] if department else ["科别"]) + missing + ([] if print_date else ["打印时间"])
    if missing:
        raise TextRecognitionError(f"未能识别{'、'.join(missing)}，无法按申请单信息命名")
    document_type = "laboratory-request" if is_laboratory else "examination-request"
    return VisitMetadata(department, outpatient_number, print_date, hospital, document_type)


def _extract_spatial_laboratory_type(
    text_items: list[tuple[str, tuple[float, float, float, float] | None]] | None,
    image_size: tuple[int, int] | None,
) -> str | None:
    if not text_items or not image_size:
        return None
    image_width, image_height = image_size
    candidates = []
    for text, box in text_items:
        if not box:
            continue
        candidate = re.sub(r"\s+", "", text).strip("：:")
        center_x = (box[0] + box[2]) / 2
        center_y = (box[1] + box[3]) / 2
        if (
            center_x < image_width * 0.35
            or center_y > image_height * 0.75
            or len(candidate) > 20
            or not re.search(r"[A-Za-z\u4e00-\u9fff]", candidate)
            or _extract_date([candidate])
            or any(token in candidate for token in (
                "检测结果", "检验报告单", "检验类型", "检验项目", "检查类型",
                "住院号", "门诊号", "报告时间", "医院", "科别", "科室",
            ))
        ):
            continue
        candidates.append((center_y, abs(center_x - image_width), candidate))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]


def _extract_known_laboratory_type(texts: list[str]) -> str | None:
    patterns = (
        r"日间术前[0-9一二三四五六七八九十百]+项",
        r"甲功[0-9一二三四五六七八九十百]+项?",
        r"A[-－]?TSHR",
        r"血常规\+血型",
        r"凝血六项",
        r"血常规",
    )
    for text in texts:
        compact = re.sub(r"\s+", "", text)
        for pattern in patterns:
            match = re.search(pattern, compact, flags=re.IGNORECASE)
            if match:
                return match.group(0).replace("－", "-")
    return None


def extract_laboratory_report_metadata(
    texts: list[str],
    require_marker: bool = True,
    text_items: list[tuple[str, tuple[float, float, float, float] | None]] | None = None,
    image_size: tuple[int, int] | None = None,
) -> VisitMetadata:
    compact_texts = [re.sub(r"\s+", "", text) for text in texts]
    if require_marker and not any("检验报告单" in text for text in compact_texts):
        raise TextRecognitionError("未识别到检验报告单标识")
    department = _extract_labeled_value(texts, ("科别", "就诊科室", "就诊科", "科室"))
    outpatient_number = _extract_labeled_value(
        texts,
        ("住院号/门诊号", "住院/门诊号", "门诊号码", "门诊号"),
    )
    if outpatient_number:
        number_matches = re.findall(r"[A-Za-z0-9]+", outpatient_number)
        outpatient_number = next(
            (value for value in number_matches if any(char.isdigit() for char in value)),
            outpatient_number,
        )
    report_time = _extract_labeled_value(texts, ("报告时间", "报告日期"))
    report_date = _extract_date([report_time]) if report_time else None
    if not report_date:
        for index, text in enumerate(texts):
            compact = re.sub(r"[\s.:：]+", "", text).upper()
            if "报告时间" in compact or "REPORTDATE" in compact:
                report_date = _extract_date(texts[index:index + 6])
                if report_date:
                    break
    if not report_date:
        document_dates = _extract_all_dates(texts)
        report_date = max(document_dates) if document_dates else None
    test_type = _extract_known_laboratory_type(texts)
    if not test_type:
        test_type = _extract_labeled_value(
            texts,
            ("检验类型", "检验项目", "项目名称", "检查类型"),
        )
    if not test_type:
        test_type = _extract_spatial_laboratory_type(text_items, image_size)
    if test_type in {"检测结果", "检验结果", "检查结果"}:
        test_type = None
    mapped_hospital, identifier_missing = _resolve_hospital(outpatient_number, "住院/门诊号")
    hospital = _recognize_hospital_name(texts) or mapped_hospital
    if hospital and outpatient_number:
        identifier_missing = []
    missing = ([] if hospital else ["医院"])
    missing += ([] if department else ["科别"])
    missing += identifier_missing
    missing += ([] if report_date else ["报告时间"])
    missing += ([] if test_type else ["检验类型"])
    if missing:
        raise TextRecognitionError(f"未能识别{'、'.join(missing)}，无法按检验报告单信息命名")
    return VisitMetadata(
        department,
        outpatient_number,
        report_date,
        hospital,
        "laboratory-report",
        test_type or "",
    )


def extract_examination_report_metadata(texts: list[str], require_marker: bool = True) -> VisitMetadata:
    compact_texts = [re.sub(r"\s+", "", text) for text in texts]
    if require_marker and not any("检查报告单" in text for text in compact_texts):
        raise TextRecognitionError("未识别到检查报告单标识")
    department = _extract_labeled_value(texts, ("送检科室", "送检科", "科别", "科室"))
    outpatient_number = _extract_labeled_value(texts, ("门诊号码", "门诊号"))
    if outpatient_number:
        number_match = re.search(r"[A-Za-z0-9]+", outpatient_number)
        outpatient_number = number_match.group(0) if number_match else outpatient_number
    received_date = _extract_date([_extract_labeled_value(texts, ("收到日期", "收到时间")) or ""])
    if not received_date:
        for index, text in enumerate(texts):
            compact = re.sub(r"[\s.:：]+", "", text)
            if "收到日期" in compact or "收到时间" in compact:
                received_date = _extract_date(texts[index:index + 5])
                if received_date:
                    break
    if not received_date:
        dates = _extract_all_dates(texts)
        received_date = max(dates) if dates else None
    mapped_hospital, identifier_missing = _resolve_hospital(outpatient_number, "门诊号")
    hospital = _recognize_hospital_name(texts) or mapped_hospital
    if hospital and outpatient_number:
        identifier_missing = []
    missing = ([] if hospital else ["医院"])
    missing += ([] if department else ["送检科室"])
    missing += identifier_missing
    missing += ([] if received_date else ["收到日期"])
    if missing:
        raise TextRecognitionError(f"未能识别{'、'.join(missing)}，无法按检查报告单信息命名")
    return VisitMetadata(department, outpatient_number, received_date, hospital, "examination-report")


def extract_visit_metadata(
    texts: list[str],
    reference_year: int | None = None,
    text_items: list[tuple[str, tuple[float, float, float, float] | None]] | None = None,
    image_size: tuple[int, int] | None = None,
) -> VisitMetadata:
    compact_texts = [re.sub(r"\s+", "", text) for text in texts]
    if any("医疗保险处方" in text for text in compact_texts):
        return extract_prescription_metadata(texts)
    if any("检查申请单" in text or "检验申请报告单" in text for text in compact_texts):
        return extract_application_metadata(texts, reference_year=reference_year)
    if any("检验报告单" in text for text in compact_texts):
        return extract_laboratory_report_metadata(texts, text_items=text_items, image_size=image_size)
    if any("检查报告单" in text for text in compact_texts):
        return extract_examination_report_metadata(texts)
    department = _extract_labeled_value(texts, ("就诊科室", "就诊科"))
    outpatient_number = _extract_labeled_value(
        texts,
        ("门诊号", "门诊号码", "ID号", "ID号码", "患者ID", "患者ID号"),
    )
    if outpatient_number:
        identifier_match = re.search(r"[A-Za-z0-9]+", outpatient_number)
        outpatient_number = identifier_match.group(0) if identifier_match else outpatient_number
    if not outpatient_number or not OUTPATIENT_HOSPITALS.get(_normalize_identifier(outpatient_number)):
        outpatient_number = _find_configured_identifier(texts) or outpatient_number
    visit_date_text = _extract_labeled_value(texts, ("就诊日期", "就诊时间"))
    visit_date = _extract_date([visit_date_text]) if visit_date_text else None
    hospital, identifier_missing = _resolve_hospital(outpatient_number, "门诊号")
    missing = ([] if department else ["就诊科室"])
    missing += identifier_missing
    missing += ([] if visit_date else ["就诊日期"])
    if missing:
        raise TextRecognitionError(f"未能识别{'、'.join(missing)}，无法按就诊信息命名")
    return VisitMetadata(department, outpatient_number, visit_date, hospital)


def recognize_image(
    image: np.ndarray,
    profile: str = PROFILE_GENERAL,
    reference_year: int | None = None,
) -> RecognitionResult:
    profile = validate_profile(profile)
    logger.info("开始图片文字识别: profile=%s image_size=%sx%s", profile, image.shape[1], image.shape[0])
    text_items = _recognize_text_items(image)
    texts = [text for text, _ in text_items]
    if not texts:
        raise TextRecognitionError("未识别到任何文字")
    document_metadata = extract_document_metadata(texts) if profile == PROFILE_DOCUMENT else None
    visit_metadata = None
    if profile == PROFILE_MEDICAL_RECORD:
        visit_metadata = extract_visit_metadata(texts, reference_year, text_items, (image.shape[1], image.shape[0]))
    elif profile == PROFILE_MEDICAL_PRESCRIPTION:
        visit_metadata = extract_prescription_metadata(texts)
    elif profile == PROFILE_MEDICAL_APPLICATION:
        visit_metadata = extract_application_metadata(texts, reference_year=reference_year)
    elif profile == PROFILE_MEDICAL_LAB_REPORT:
        visit_metadata = extract_laboratory_report_metadata(texts, text_items=text_items, image_size=(image.shape[1], image.shape[0]))
    elif profile == PROFILE_MEDICAL_EXAM_REPORT:
        visit_metadata = extract_examination_report_metadata(texts)
    logger.info("文字识别完成: profile=%s text_count=%s", profile, len(texts))
    return RecognitionResult(profile, texts, document_metadata, visit_metadata)


def recognize_file(
    input_path: str | Path,
    profile: str = PROFILE_GENERAL,
    pdf_max_dimension: int | None = None,
) -> RecognitionResult:
    source_path = Path(input_path)
    logger.info("开始读取识别文件: path=%s profile=%s", source_path, profile)
    if source_path.suffix.lower() == ".pdf":
        try:
            import fitz
            document = fitz.open(source_path)
            if not document.page_count:
                raise ValueError("PDF 不包含页面")
            page = document[0]
            scale = 2.0
            if pdf_max_dimension:
                scale = min(scale, pdf_max_dimension / max(page.rect.width, page.rect.height))
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3)
            creation_date = (document.metadata or {}).get("creationDate", "")
            year_match = re.search(r"(?<!\d)((?:19|20)\d{2})", creation_date)
            reference_year = int(year_match.group(1)) if year_match else None
            document.close()
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError(f"无法读取 PDF 首页: {input_path}") from exc
        return recognize_image(image, profile, reference_year)
    try:
        with Image.open(source_path) as source:
            image = np.asarray(ImageOps.exif_transpose(source).convert("RGB"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取图片: {input_path}") from exc
    return recognize_image(image, profile)


def _available_output_path(source: Path, base_name: str) -> Path:
    candidate, counter = source.with_name(f"{base_name}{source.suffix}"), 2
    while candidate.exists() and candidate != source:
        candidate = source.with_name(f"{base_name}_{counter}{source.suffix}")
        counter += 1
    return candidate


def _format_filename_date(value: str) -> str:
    compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", value or "")
    if compact:
        return f"{compact.group(1)}-{compact.group(2)}-{compact.group(3)}"
    dashed = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value or "")
    if dashed:
        return value
    raise TextRecognitionError(f"无法将日期转换为文件名格式: {value}")


def output_path_for_document(source_path: str | Path, metadata: DocumentMetadata) -> Path:
    safe_title = _INVALID_FILENAME_CHARS.sub("_", metadata.title).strip(" ._")[:80]
    if not safe_title:
        raise TextRecognitionError("识别到的标题无法用于文件名")
    filename_date = _format_filename_date(metadata.document_date)
    return _available_output_path(Path(source_path), f"{filename_date}_{safe_title}")


def output_path_for_medical_record(source_path: str | Path, metadata: VisitMetadata) -> Path:
    if metadata.document_type == "laboratory-report" and not metadata.test_type:
        raise TextRecognitionError("检验报告单缺少检验类型，无法按新命名规范命名")
    safe_department = _INVALID_FILENAME_CHARS.sub("_", metadata.department).strip(" ._")[:80]
    if not safe_department:
        raise TextRecognitionError("识别到的就诊科室无法用于文件名")
    suffixes = {
        "prescription": "处方",
        "examination-request": "检查申请单",
        "laboratory-request": "检验申请报告单",
        "laboratory-report": "检验报告单",
        "examination-report": "检查报告单",
    }
    suffix = suffixes.get(metadata.document_type)
    filename_date = _format_filename_date(metadata.visit_date)
    suffix_text = f"_{suffix}" if suffix else ""
    if metadata.document_type == "laboratory-report" and metadata.test_type:
        safe_test_type = _INVALID_FILENAME_CHARS.sub("_", metadata.test_type).strip(" ._")[:80]
        if safe_test_type:
            suffix_text += f"_{safe_test_type}"
    return _available_output_path(
        Path(source_path),
        f"{filename_date}_{metadata.hospital}_{safe_department}{suffix_text}",
    )


def save_recognition_result(result: RecognitionResult, output_path: str | Path) -> Path:
    destination = Path(output_path).expanduser()
    if destination.suffix.lower() != ".txt":
        raise ValueError("识别结果输出文件必须是 .txt")
    if not destination.parent.is_dir():
        raise ValueError(f"输出目录不存在: {destination.parent}")
    lines = [f"识别配置：{PROFILE_LABELS[result.profile]}"]
    if result.document_metadata:
        lines.extend((f"标题：{result.document_metadata.title}", f"日期：{result.document_metadata.document_date}"))
    if result.visit_metadata:
        number_label = (
            "就诊卡号" if result.visit_metadata.document_type == "prescription"
            else "ID号" if result.visit_metadata.hospital == "友谊医院"
            else "门诊号"
        )
        date_labels = {
            "examination-request": "打印日期",
            "laboratory-request": "打印日期",
            "laboratory-report": "报告日期",
            "examination-report": "收到日期",
        }
        date_label = date_labels.get(result.visit_metadata.document_type, "就诊日期")
        lines.extend((f"就诊科室：{result.visit_metadata.department}", f"{number_label}：{result.visit_metadata.outpatient_number}", f"{date_label}：{result.visit_metadata.visit_date}", f"就诊医院：{result.visit_metadata.hospital}"))
        if result.visit_metadata.test_type:
            lines.append(f"检验类型：{result.visit_metadata.test_type}")
    destination.write_text("\n".join(lines + ["", "识别文本：", result.content, ""]), encoding="utf-8")
    logger.info("识别结果已保存: %s", destination)
    return destination


def main():
    parser = argparse.ArgumentParser(description="图片文字识别组件")
    parser.add_argument("--input", required=True, action="append", help="待识别图片或 PDF 路径（可重复指定；PDF 识别第一页）")
    parser.add_argument("--profile", default=PROFILE_GENERAL, choices=PROFILE_LABELS)
    parser.add_argument("--output", help="识别文本输出路径（.txt）")
    parser.add_argument("--metadata-output", help="命名元数据输出路径（.json）")
    parser.add_argument("--batch-metadata-output", help="批量命名元数据输出路径（.json）")
    parser.add_argument("--pdf-max-dimension", type=int, help="限制 PDF 首页渲染后的最长边像素")
    parser.add_argument("--progress-offset", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--progress-total", type=int, default=0, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.output and not args.metadata_output and not args.batch_metadata_output:
        parser.error("至少需要指定 --output、--metadata-output 或 --batch-metadata-output")
    if len(args.input) > 1 and (args.output or args.metadata_output):
        parser.error("批量识别请使用 --batch-metadata-output")

    if args.batch_metadata_output:
        batch_results = []
        output_path = Path(args.batch_metadata_output)
        output_path.write_text("[]", encoding="utf-8")
        total = args.progress_total or args.progress_offset + len(args.input)
        for index, input_path in enumerate(args.input, start=1):
            try:
                result = recognize_file(input_path, args.profile, args.pdf_max_dimension)
                metadata = result.visit_metadata or result.document_metadata
                if not metadata:
                    raise TextRecognitionError("当前识别配置不提供文件命名元数据")
                batch_results.append({"input_path": input_path, "metadata": asdict(metadata)})
                message = f"[完成] 已识别: {input_path}"
            except Exception as exc:
                logger.warning("批量识别跳过文件: path=%s error=%s", input_path, exc)
                batch_results.append({"input_path": input_path, "error": str(exc)})
                message = f"[跳过] {input_path}: {exc}"
            output_path.write_text(json.dumps(batch_results, ensure_ascii=False), encoding="utf-8")
            print(message, flush=True)
            print(f"[进度] {args.progress_offset + index}/{total}", flush=True)
        print(f"批量文档命名元数据已保存: {args.batch_metadata_output}", flush=True)
        return

    result = recognize_file(args.input[0], args.profile, args.pdf_max_dimension)
    if args.output:
        print(f"识别结果已保存: {save_recognition_result(result, args.output)}")
    if args.metadata_output:
        metadata = result.visit_metadata or result.document_metadata
        if not metadata:
            raise TextRecognitionError("当前识别配置不提供文件命名元数据")
        Path(args.metadata_output).write_text(json.dumps(asdict(metadata), ensure_ascii=False), encoding="utf-8")
        print(f"文档命名元数据已保存: {args.metadata_output}")


if __name__ == "__main__":
    main()
