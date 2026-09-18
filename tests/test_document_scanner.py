import sys
import tempfile
import unittest
from pathlib import Path

try:
    import cv2
    import numpy as np
except ModuleNotFoundError:
    cv2 = None
    np = None


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

if cv2 is not None:
    from documentScanner import DocumentDetectionError, correct_document, detect_true_color, detect_document_corners, extract_document, output_path_for_document, remove_small_black_artifacts, whiten_border_black_pixels


@unittest.skipIf(cv2 is None, "OpenCV is not installed")
class DocumentScannerTest(unittest.TestCase):
    def setUp(self):
        document = np.full((500, 700, 3), 245, dtype=np.uint8)
        cv2.rectangle(document, (25, 25), (675, 475), (30, 30, 30), 8)
        canvas = np.full((900, 1000, 3), (65, 100, 75), dtype=np.uint8)
        source_corners = np.array([[0, 0], [699, 0], [699, 499], [0, 499]], dtype=np.float32)
        photo_corners = np.array([[170, 145], [825, 95], [850, 735], [115, 775]], dtype=np.float32)
        transform = cv2.getPerspectiveTransform(source_corners, photo_corners)
        warped = cv2.warpPerspective(document, transform, (1000, 900))
        mask = cv2.warpPerspective(np.full(document.shape[:2], 255, dtype=np.uint8), transform, (1000, 900))
        self.photo = np.where(mask[:, :, None] > 0, warped, canvas)

    def test_detects_and_corrects_a_perspective_document(self):
        corners = detect_document_corners(self.photo)
        corrected = correct_document(self.photo, corners)
        self.assertEqual(corners.shape, (4, 2))
        self.assertGreater(corrected.shape[1], 650)
        self.assertLess(corrected.shape[0], self.photo.shape[0])

    def test_extract_document_writes_requested_output(self):
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "photo.jpg"
            output_path = Path(directory) / "scanned.png"
            self.assertTrue(cv2.imwrite(str(input_path), self.photo))
            self.assertTrue(extract_document(input_path, output_path).output_path.is_file())

    def test_rejects_photo_without_a_document_boundary(self):
        with self.assertRaises(DocumentDetectionError):
            detect_document_corners(np.full((600, 800, 3), 120, dtype=np.uint8))

    def test_builds_output_name_in_output_directory(self):
        output = output_path_for_document("photo.jpeg", "/tmp/scanned")
        self.assertEqual(output.name, "photo_scanned.jpeg")
        self.assertEqual(output.parent, Path("/tmp/scanned"))

    def test_detects_color_and_black_white_documents(self):
        black_white = np.full((100, 100, 3), 240, dtype=np.uint8)
        black_white[40:60, 40:60] = (20, 20, 20)
        color = black_white.copy()
        color[10:40, 10:40] = (20, 80, 220)
        self.assertFalse(detect_true_color(black_white)[0])
        self.assertTrue(detect_true_color(color)[0])

    def test_removes_black_border_and_isolated_dot(self):
        image = np.full((100, 120, 3), 245, dtype=np.uint8)
        image[:4] = 0
        image[:, :3] = 0
        cleaned, whitened_pixels = whiten_border_black_pixels(image, border_pixels=20)
        self.assertEqual(cleaned.shape, image.shape)
        self.assertGreater(whitened_pixels, 0)
        self.assertTrue(np.all(cleaned[:20, :][image[:20, :, 0] == 0] == 255))

        binary = np.full((40, 40), 255, dtype=np.uint8)
        binary[10:13, 10:13] = 0
        cleaned = remove_small_black_artifacts(binary)
        self.assertEqual(int(np.sum(cleaned == 0)), 0)
