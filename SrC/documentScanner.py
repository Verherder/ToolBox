from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from toolboxLogger import get_logger


logger = get_logger("document_scanner")
SUPPORTED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".bmp"}
BLACK_WHITE_FILTER_MAX_DIMENSION = 3200


class DocumentDetectionError(RuntimeError):
    """Raised when a document boundary cannot be confidently detected."""


@dataclass(frozen=True)
class DocumentScanResult:
    output_path: Path
    source_size: tuple[int, int]
    output_size: tuple[int, int]
    corners: np.ndarray
    filter_mode: str


def output_path_for_document(input_path: str | Path, output_dir: str | Path, relative_parent: str | Path = "", suffix: str = "_scanned") -> Path:
    source = Path(input_path)
    output_root = Path(output_dir).expanduser()
    extension = source.suffix.lower() if source.suffix.lower() in {".jpg", ".jpeg", ".png"} else ".jpg"
    return output_root / Path(relative_parent) / f"{source.stem}{suffix}{extension}"


def _load_image(image_path: str | Path) -> np.ndarray:
    try:
        with Image.open(image_path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取图片: {image_path}") from exc


def _order_corners(corners: np.ndarray) -> np.ndarray:
    points = np.asarray(corners, dtype=np.float32).reshape(4, 2)
    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    clockwise = points[np.argsort(angles)]
    return np.roll(clockwise, -np.argmin(clockwise.sum(axis=1)), axis=0)


def _resize_for_detection(image: np.ndarray, max_dimension: int = 1600) -> tuple[np.ndarray, float]:
    height, width = image.shape[:2]
    largest_dimension = max(height, width)
    if largest_dimension <= max_dimension:
        return image, 1.0
    scale = max_dimension / largest_dimension
    return cv2.resize(image, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA), scale


def detect_document_corners(image: np.ndarray) -> np.ndarray:
    preview, scale = _resize_for_detection(image)
    gray = cv2.cvtColor(preview, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    edges = cv2.morphologyEx(
        edges,
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)),
        iterations=2,
    )
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    minimum_area = preview.shape[0] * preview.shape[1] * 0.08
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        if cv2.contourArea(contour) < minimum_area:
            break
        corners = cv2.approxPolyDP(contour, 0.02 * cv2.arcLength(contour, True), True)
        if len(corners) == 4 and cv2.isContourConvex(corners):
            return _order_corners(corners.reshape(4, 2) / scale)
    raise DocumentDetectionError("未识别到完整文档边缘。请确保文档四角清晰可见、与背景有足够对比，并尽量避免阴影或反光。")


def correct_document(image: np.ndarray, corners: np.ndarray) -> np.ndarray:
    top_left, top_right, bottom_right, bottom_left = _order_corners(corners)
    width = round(max(np.linalg.norm(bottom_right - bottom_left), np.linalg.norm(top_right - top_left)))
    height = round(max(np.linalg.norm(top_right - bottom_right), np.linalg.norm(top_left - bottom_left)))
    if width < 2 or height < 2:
        raise DocumentDetectionError("识别到的文档尺寸无效，请使用包含完整文档的照片。")
    destination = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32)
    transform = cv2.getPerspectiveTransform(np.array([top_left, top_right, bottom_right, bottom_left], dtype=np.float32), destination)
    return cv2.warpPerspective(image, transform, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def whiten_border_black_pixels(image: np.ndarray, border_pixels: int = 20) -> tuple[np.ndarray, int]:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape
    border_pixels = max(0, min(int(border_pixels), min(height, width) // 2))
    if border_pixels == 0:
        return image, 0
    border = np.zeros_like(gray, dtype=bool)
    border[:border_pixels, :] = True
    border[height - border_pixels:, :] = True
    border[:, :border_pixels] = True
    border[:, width - border_pixels:] = True
    black_pixels = border & (gray < 90)
    cleaned = image.copy()
    cleaned[black_pixels] = (255, 255, 255)
    return cleaned, int(np.count_nonzero(black_pixels))


def remove_small_black_artifacts(binary: np.ndarray) -> np.ndarray:
    foreground = (binary == 0).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(foreground, connectivity=8)
    cleaned = binary.copy()
    for label in range(1, count):
        _, _, width, height, area = stats[label]
        if area <= 18 and width <= 7 and height <= 7:
            cleaned[labels == label] = 255
    return cleaned


def detect_true_color(image: np.ndarray) -> tuple[bool, float]:
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    saturation = hsv[:, :, 1]
    value = hsv[:, :, 2]
    colored_pixels = (saturation >= 35) & (value >= 45)
    color_ratio = float(np.mean(colored_pixels))
    return color_ratio >= 0.01, color_ratio


def enhance_document(image: np.ndarray, border_trim_pixels: int = 20, filter_mode: str = "auto", repair_borders: bool = True) -> tuple[np.ndarray, str, float]:
    if filter_mode not in {"auto", "black-white", "color"}:
        raise ValueError("校正模式必须是 auto、black-white 或 color")
    if repair_borders:
        image, whitened_pixels = whiten_border_black_pixels(image, border_trim_pixels)
        logger.info("边界黑色像素转白: requested=%s whitened_pixels=%s", border_trim_pixels, whitened_pixels)
    is_color, color_ratio = detect_true_color(image)
    if filter_mode == "black-white":
        is_color = False
    elif filter_mode == "color":
        is_color = True
    if is_color:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
        lightness, green_red, blue_yellow = cv2.split(lab)
        lightness = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(lightness)
        enhanced = cv2.cvtColor(cv2.merge((lightness, green_red, blue_yellow)), cv2.COLOR_LAB2BGR)
        blurred = cv2.GaussianBlur(enhanced, (0, 0), 1.2)
        enhanced = cv2.addWeighted(enhanced, 1.15, blurred, -0.15, 0)
        return enhanced, "彩色增强", color_ratio

    filter_image, filter_scale = _resize_for_detection(image, BLACK_WHITE_FILTER_MAX_DIMENSION)
    gray = cv2.cvtColor(filter_image, cv2.COLOR_BGR2GRAY)
    background = cv2.GaussianBlur(gray, (0, 0), 21)
    normalized = cv2.divide(gray, background, scale=255)
    normalized = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(normalized)
    scanned = cv2.adaptiveThreshold(
        normalized,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        15,
    )
    scanned = cv2.morphologyEx(scanned, cv2.MORPH_CLOSE, np.ones((2, 2), dtype=np.uint8))
    if filter_scale != 1.0:
        scanned = cv2.resize(scanned, (image.shape[1], image.shape[0]), interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(scanned, cv2.COLOR_GRAY2BGR), "黑白扫描", color_ratio


def extract_document(input_path: str | Path, output_path: str | Path, border_trim_pixels: int = 20, filter_mode: str = "auto") -> DocumentScanResult:
    logger.info("开始提取文档: input=%s output=%s", input_path, output_path)
    source = _load_image(input_path)
    corners = detect_document_corners(source)
    corrected = correct_document(source, corners)
    corrected, filter_label, color_ratio = enhance_document(corrected, border_trim_pixels, filter_mode)
    destination = Path(output_path).expanduser()
    if destination.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        raise ValueError("输出图片格式仅支持 .jpg、.jpeg 或 .png")
    if not destination.parent.is_dir():
        raise ValueError(f"输出目录不存在: {destination.parent}")
    if not cv2.imwrite(str(destination), corrected):
        raise RuntimeError(f"无法写入输出图片: {destination}")
    source_height, source_width = source.shape[:2]
    output_height, output_width = corrected.shape[:2]
    logger.info("文档提取完成: output=%s source_size=%sx%s output_size=%sx%s filter=%s color_ratio=%.3f", destination, source_width, source_height, output_width, output_height, filter_label, color_ratio)
    return DocumentScanResult(destination, (source_width, source_height), (output_width, output_height), corners, filter_label)


def correct_document_image(input_path: str | Path, output_path: str | Path, border_trim_pixels: int = 20, filter_mode: str = "auto") -> DocumentScanResult:
    logger.info("开始透视校正: input=%s output=%s", input_path, output_path)
    source = _load_image(input_path)
    corners = detect_document_corners(source)
    corrected = correct_document(source, corners)
    destination = Path(output_path).expanduser()
    if destination.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        raise ValueError("输出图片格式仅支持 .jpg、.jpeg 或 .png")
    if not destination.parent.is_dir():
        raise ValueError(f"输出目录不存在: {destination.parent}")
    if not cv2.imwrite(str(destination), corrected):
        raise RuntimeError(f"无法写入输出图片: {destination}")
    source_height, source_width = source.shape[:2]
    output_height, output_width = corrected.shape[:2]
    logger.info("透视校正完成: output=%s source_size=%sx%s output_size=%sx%s", destination, source_width, source_height, output_width, output_height)
    return DocumentScanResult(destination, (source_width, source_height), (output_width, output_height), corners, "透视校正")


def scan_document_image(input_path: str | Path, output_path: str | Path, border_trim_pixels: int = 20, filter_mode: str = "auto") -> DocumentScanResult:
    logger.info("开始扫描增强: input=%s output=%s", input_path, output_path)
    source = _load_image(input_path)
    scanned, filter_label, color_ratio = enhance_document(source, border_trim_pixels, filter_mode)
    destination = Path(output_path).expanduser()
    if destination.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        raise ValueError("输出图片格式仅支持 .jpg、.jpeg 或 .png")
    if not destination.parent.is_dir():
        raise ValueError(f"输出目录不存在: {destination.parent}")
    if not cv2.imwrite(str(destination), scanned):
        raise RuntimeError(f"无法写入输出图片: {destination}")
    source_height, source_width = source.shape[:2]
    logger.info("扫描增强完成: output=%s source_size=%sx%s filter=%s color_ratio=%.3f", destination, source_width, source_height, filter_label, color_ratio)
    return DocumentScanResult(destination, (source_width, source_height), (source_width, source_height), np.empty((0, 2), dtype=np.float32), filter_label)


def repair_document_borders(input_path: str | Path, output_path: str | Path, border_trim_pixels: int = 20) -> DocumentScanResult:
    logger.info("开始修复文档黑边: input=%s output=%s", input_path, output_path)
    source = _load_image(input_path)
    repaired, whitened_pixels = whiten_border_black_pixels(source, border_trim_pixels)
    logger.info("文档黑边修复: requested=%s whitened_pixels=%s", border_trim_pixels, whitened_pixels)
    destination = Path(output_path).expanduser()
    if destination.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        raise ValueError("输出图片格式仅支持 .jpg、.jpeg 或 .png")
    if not destination.parent.is_dir():
        raise ValueError(f"输出目录不存在: {destination.parent}")
    if not cv2.imwrite(str(destination), repaired):
        raise RuntimeError(f"无法写入输出图片: {destination}")
    source_height, source_width = source.shape[:2]
    return DocumentScanResult(destination, (source_width, source_height), (source_width, source_height), np.empty((0, 2), dtype=np.float32), "黑边修复")


def manual_correct_document(input_path: str | Path, output_path: str | Path, corners: np.ndarray, border_trim_pixels: int = 20, filter_mode: str = "auto") -> DocumentScanResult:
    logger.info("开始手动校正: input=%s output=%s", input_path, output_path)
    source = _load_image(input_path)
    corrected = correct_document(source, np.asarray(corners, dtype=np.float32))
    destination = Path(output_path).expanduser()
    if destination.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        raise ValueError("输出图片格式仅支持 .jpg、.jpeg 或 .png")
    if not destination.parent.is_dir():
        raise ValueError(f"输出目录不存在: {destination.parent}")
    if not cv2.imwrite(str(destination), corrected):
        raise RuntimeError(f"无法写入输出图片: {destination}")
    source_height, source_width = source.shape[:2]
    output_height, output_width = corrected.shape[:2]
    logger.info("手动透视校正完成: output=%s source_size=%sx%s output_size=%sx%s", destination, source_width, source_height, output_width, output_height)
    return DocumentScanResult(destination, (source_width, source_height), (output_width, output_height), np.asarray(corners, dtype=np.float32), "手动透视校正")
