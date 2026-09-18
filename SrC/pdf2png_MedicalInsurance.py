import os, re, sys, argparse
from pathlib import Path
import fitz  # PyMuPDF÷
import numpy as np
from PIL import Image
from textRecognition import OUTPATIENT_HOSPITALS, PROFILE_MEDICAL_INVOICE, recognize_image
from toolboxLogger import get_logger


logger = get_logger("medical_insurance")


DEFAULT_MEDICAL_ROOT_DIR = '/Users/jiaming/Library/CloudStorage/OneDrive-mails.ucas.edu.cn/Medical/'
_COMPLETED_INVOICE_FILENAME = re.compile(
    r'^\d{4}-\d{2}-\d{2}_[^_]+_-?\d+(?:\.\d+)?_-?\d+(?:\.\d+)?_[^_]+$'
)


def _format_filename_date(value):
    match = re.fullmatch(r'(\d{4})(\d{2})(\d{2})', value or '')
    if not match:
        raise ValueError(f'无法转换发票日期为文件名格式: {value}')
    return f'{match.group(1)}-{match.group(2)}-{match.group(3)}'


def _find_medical_department(record_dir, date_value, hospital):
    date_dashed = _format_filename_date(date_value)
    date_compact = date_dashed.replace('-', '')
    medical_record_dir = record_dir
    if not os.path.isdir(medical_record_dir):
        raise FileNotFoundError(f'病历目录不存在: {medical_record_dir}')

    for path in sorted(Path(medical_record_dir).rglob('*')):
        if not path.is_file():
            continue
        fields = path.stem.split('_')
        if len(fields) >= 3 and fields[0] in {date_dashed, date_compact} and fields[1] == hospital:
            department = fields[2].strip()
            if department:
                return department
    raise ValueError(f'未找到 {date_dashed}_{hospital} 对应的病历科室')

class MedicalInsuranceInvoiceDeal():
    def __init__(self, root_dir=None, pdf_dir=None, pic_dir=None, record_dir=None) -> None:
        root_dir = root_dir or DEFAULT_MEDICAL_ROOT_DIR
        self.root_dir = root_dir
        self.record_dir = record_dir or os.path.join(root_dir, '病历')
        self.pdf_dir = pdf_dir or os.path.join(root_dir, 'Medical_Insurance_PDF/')  # 设置PDF文件所在的目录
        self.pic_dir = pic_dir or os.path.join(root_dir, 'Medical_Insurance_PNG/')  # 设置输出图片的目录
        if not self.pdf_dir.endswith('/'):
            self.pdf_dir += '/'
        if not self.pic_dir.endswith('/'):
            self.pic_dir += '/'
        self.current_file = None  # 添加当前处理文件的记录
        self.hospital_dict = OUTPATIENT_HOSPITALS
     
    def log_error(self, error_msg, exception=None, full_text=None):
        """统一的错误日志记录方法"""
        error_location = f"当前处理文件: {self.current_file}" if self.current_file else "未在处理文件"
        full_error = f"[错误位置]: {error_location}\n[错误信息]: {error_msg}"
        if exception:
            full_error += f"\n[异常详情]: {str(exception)}"
        if full_text:
            full_error += f"\n[完整文本]: {full_text}"
        print(full_error, flush=True)

    def process_pdfs(self, mode="rename"):
        logger.info("开始处理医保 PDF: mode=%s pdf_dir=%s png_dir=%s", mode, self.pdf_dir, self.pic_dir)
        filenames = sorted(os.listdir(self.pdf_dir))
        pdf_filenames = [
            filename for filename in filenames
            if filename.lower().endswith('.pdf') and filename != "temp.pdf"
        ]
        total = len(pdf_filenames)
        for index, filename in enumerate(pdf_filenames, start=1):
            pdf_path = os.path.join(self.pdf_dir, filename)
            if mode == "rename" and _COMPLETED_INVOICE_FILENAME.fullmatch(os.path.splitext(filename)[0]):
                print(f"[跳过 {index}/{total}] 文件名已符合规范: {filename}", flush=True)
                continue
            if not filename.lower().endswith('.pdf') or filename == "temp.pdf":
                continue
            
            try:
                self.current_file = pdf_path
                print(f"[处理 {index}/{total}] {filename}", flush=True)

                # paddleocr需要识别图像，无法直接识别pdf
                image = self.pdf2png(pdf_path, is_rename=(mode=="rename"))
                if mode == "rename":
                    self.file_renamer(full_path=pdf_path,
                                      new_name=self.build_new_name(image=image))
                elif mode == "png":
                    img_name, _ = os.path.splitext(filename)
                    img_path = os.path.join(self.pic_dir, f'{img_name}.png')
                    if not os.path.exists(img_path):
                        image.save(img_path, 'PNG')
                        print(f'已转换并保存图片：{img_name}', flush=True)
                self.current_file = None
            except Exception as e:
                self.log_error(f'处理PDF文件时发生错误', e)
                self.current_file = None

        print('所有PDF文件处理完成。', flush=True)
        logger.info("医保 PDF 处理完成: mode=%s", mode)

    def rename_pdfs(self):
        self.process_pdfs(mode="rename")

    def generate_png(self):
        os.makedirs(self.pic_dir, exist_ok=True)
        self.process_pdfs(mode="png")

    def pdf2png(self, pdf_path, is_rename=True, dpi=200):
        """
        is_rename:
            True: 只需要第一页图像，用于文字内容识别
            False: 用PyMuPDF渲染PDF为图片，自动裁剪内容区域，拼成长图，并返回
        """
        try:
            doc = fitz.open(pdf_path)   # 支持中文路径
            images = []
            for page in doc:
                # 渲染整页，不做内容裁剪
                mat = fitz.Matrix(dpi/72, dpi/72)
                pix = page.get_pixmap(matrix=mat, alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                if is_rename:
                    return img
                images.append(img)

            if not len(images):
                self.log_error('PDF转换为图片失败', full_text=pdf_path)
            
            # 多页拼接成长图
            widths, heights = zip(*(img.size for img in images))
            new_img = Image.new('RGB', 
                                (max(widths), sum(heights)), 
                                (255, 255, 255))
            y_offset = 0
            for img in images:
                new_img.paste(img, (0, y_offset))
                y_offset += img.height
            return new_img
        except Exception as e:
            raise Exception(self.log_error('PDF转换为图片失败', e, full_text=pdf_path))

    def clean_text_pytesseract(self, text):
        """
        从 文本 内容中移除所有 (cid:数字) 这样的内容。
        :return: 移除了 (cid:数字) 的 文本 内容
        """
        # 使用正则表达式移除 (cid:数字) 模式
        cleaned_content = re.sub(r'\(cid:\d+\)', '', text)
        # 去除空白行
        cleaned_content = re.sub(r'\n\s*\n', '\n', cleaned_content)
        # 去除冒号后的换行符
        cleaned_content = re.sub(r'：\s*\n', ': ', cleaned_content)
        return cleaned_content

    def info_matcher_pytesseract(self, text):
        try:
            # 提取发票字段数据
            pattern1 = r'[:：,，;；]?\s*'     # 匹配可能出现的分隔符（冒号、逗号、分号）及空白字符
            pattern2 = r'(([A-Za-z0-9]+)*+(?:\.\s?\d{1,2})?)'    # 匹配数字金额（包含小数点后两位）

            # 定义各种匹配模式
            patterns = [
                r'门诊号',              # 匹配门诊号
                r'医保统筹.{0,2}支付',   # 匹配医保统筹支付金额
                r'其他支付',            # 匹配其他支付金额
                r'个人账户支付',        # 匹配个人账户支付金额
                r'个人现金支付'         # 匹配个人现金支付金额
            ]
            patterns = [pat + pattern1 + pattern2 for pat in patterns]

            # 使用正则表达式提取各个字段信息
            date_match = re.search(r'[就诊]*日期'+ pattern1 + r'(\d{4}[-]*[_]*\d{1,2}[-]*[_]*\d{1,2})', text)  # 匹配就诊日期
            matches = [re.search(pat, text) for pat in patterns]
            matches = [date_match] + matches
            if None in matches:
                self.log_error(f"""信息提取不完整：
                    就诊日期：{date_match}
                    门诊号：{matches[1]}
                    医保统筹基金支付：{matches[2]}
                    其他支付：{matches[3]}
                    个人账户支付：{matches[4]}
                    个人现金支付：{matches[5]}""", full_text=text)
            
            # 提取匹配组的内容并处理空字符串
            matches = [m.group(1).replace(" ", "") for m in matches]
            normalized_number = re.sub(r'[^A-Za-z0-9]', '', matches[1]).lower()
            hospital = self.hospital_dict.get(normalized_number)
            if not hospital:
                self.log_error(
                    f"警告：门诊号 '{matches[1]}' 未在医疗配置中找到医院映射",
                    full_text=text,
                )
                raise ValueError(f"门诊号未配置医院映射: {matches[1]}")
            
            # 处理金额字段，如果是空字符串则设为0
            for i in range(2, len(matches)):
                try:
                    matches[i] = float(matches[i]) if matches[i] else 0.0
                except ValueError:
                    print(f"警告：无法转换金额 '{matches[i]}' 为数字，已设为0")
                    matches[i] = 0.0

            date = matches[0].replace('-', '').replace('_', '')
            total_amount = matches[2] + matches[3] + matches[4] + matches[5]
            personal_amount = matches[4] + matches[5]
            return date, hospital, total_amount, personal_amount
        except Exception as e:
            self.log_error('提取发票信息时发生错误', e)

    # 旧的识别方法，使用pytesseract识别，识别效果较差
    def build_new_name_pytesseract(self, image):
        # from pytesseract import image_to_string
        # text = image_to_string(image, lang="chi_sim")
        text = self.get_text(image=image)
        if not text:
            self.log_error('错误：未提取到文字内容')

        text = self.clean_text_pytesseract(text)
        result = self.info_matcher_pytesseract(text)
        if not result:  # 存在未匹配内容
            return False
        date, hospital, total_amount, personal_amount = result
        department = _find_medical_department(self.record_dir, date, hospital)
        new_name = f'{_format_filename_date(date)}_{hospital}_{total_amount}_{personal_amount}_{department}'
        return new_name

    # 新的识别方法，使用PaddleOCR识别，识别效果较好
    def build_new_name(self, image):
        date, hospital, total_amount, personal_amount = self.get_and_match_text(image)
        department = _find_medical_department(self.record_dir, date, hospital)
        new_name = f'{_format_filename_date(date)}_{hospital}_{total_amount}_{personal_amount}_{department}'
        return new_name

    def file_renamer(self, full_path, new_name):
        """
        重命名文件的函数

        :param full_path: 文件的完整路径 (包含文件名和扩展名)
        :param new_name: 新的文件名 (包含扩展名)
        :return: 失败抛出异常
        """
        try:
            # 获取文件所在目录
            dir_path = os.path.dirname(full_path)
            original_name = os.path.basename(full_path)  # 修改：使用basename获取文件名
            _, original_ext = os.path.splitext(original_name)  # 原文件后缀
            
            # 如果 new_name 没有后缀，继承原文件的后缀
            if not new_name.endswith(original_ext):
                new_name += original_ext

            # 构造新文件的完整路径
            new_path = os.path.join(dir_path, new_name)
            
            # 检查目标文件是否已存在
            if os.path.exists(new_path):
                self.log_error(f"目标文件已存在: {new_path}")
                raise FileExistsError(f"目标文件已存在: {new_path}")
            
            # 重命名文件
            os.rename(full_path, new_path)
            print(f"文件{original_name}已成功重命名为: {new_name}", flush=True)
        except Exception as e:
            raise Exception(self.log_error('重命名文件时发生错误', e))

    def get_and_match_text(self, image):
        """
        用 PaddleOCR 识别图片中的文字
        :return: 识别结果列表
        """
        if not isinstance(image, np.ndarray):
            image = np.array(image)
        texts = recognize_image(image, PROFILE_MEDICAL_INVOICE).texts

        targets = (
            '门诊号', '就诊日期', '就诊日',
            '医保统筹基金支付', '其他支付',
            '个人账户支付', '个人现金支付', '个人自付',
        )
        values = {}
        for item in texts:
            normalized = re.sub(r'\s+', '', str(item))
            for target in targets:
                if target not in normalized:
                    continue
                value = normalized.split('：', 1)[1] if '：' in normalized else normalized.split(':', 1)[1] if ':' in normalized else normalized.replace(target, '', 1)
                value = value.strip('：:')
                if value:
                    values.setdefault(target, value)
                    break

        outpatient_number = values.get('门诊号')
        visit_date = values.get('就诊日期') or values.get('就诊日')
        amount_values = {
            '医保统筹基金支付': values.get('医保统筹基金支付'),
            '其他支付': values.get('其他支付'),
            '个人账户支付': values.get('个人账户支付'),
            '个人现金支付': values.get('个人现金支付') or values.get('个人自付'),
        }
        missing = [label for label, value in (
            ('门诊号', outpatient_number),
            ('就诊日期', visit_date),
            *amount_values.items(),
        ) if not value]
        if missing:
            self.log_error(f"医保发票字段不完整，缺少：{'、'.join(missing)}", full_text=texts)
            raise ValueError(f"缺少医保发票字段: {'、'.join(missing)}")

        try:
            normalized_number = re.sub(r'[^A-Za-z0-9]', '', outpatient_number).lower()
            hospital = self.hospital_dict.get(normalized_number)
            if not hospital:
                self.log_error(
                    f"警告：门诊号 '{outpatient_number}' 未在医疗配置中找到医院映射",
                    full_text=texts,
                )
                raise ValueError(f"门诊号未配置医院映射: {outpatient_number}")
        except KeyError:
            raise ValueError(f"门诊号未配置医院映射: {outpatient_number}")

        amounts = {}
        for label, value in amount_values.items():
            try:
                amounts[label] = float(value)
            except ValueError:
                self.log_error(f"警告：无法转换金额 '{value}' 为数字，已设为0")
                amounts[label] = 0.0

        date = re.sub(r'[-_]', '', visit_date)
        total_amount = sum(amounts.values())
        personal_amount = amounts['个人账户支付'] + amounts['个人现金支付']
        return date, hospital, total_amount, personal_amount
    

def main():
    parser = argparse.ArgumentParser(
        description="医保发票处理：1/rename=重命名PDF，2/png=生成PNG"
    )
    parser.add_argument(
        "mode",
        nargs="?",
        default=None,
        help="处理模式：1 或 rename；2 或 png",
    )
    parser.add_argument(
        "--root-dir",
        default=DEFAULT_MEDICAL_ROOT_DIR,
        help="根目录，默认包含 Medical_Insurance_PDF 和 Medical_Insurance_PNG 子目录",
    )
    parser.add_argument("--pdf-dir", default=None, help="PDF 输入目录（可覆盖 root-dir 默认值）")
    parser.add_argument("--png-dir", default=None, help="PNG 输出目录（可覆盖 root-dir 默认值）")
    parser.add_argument("--record-dir", default=None, help="病历目录，用于匹配发票科室")
    args = parser.parse_args()

    dealer = MedicalInsuranceInvoiceDeal(
        root_dir=args.root_dir,
        pdf_dir=args.pdf_dir,
        pic_dir=args.png_dir,
        record_dir=args.record_dir,
    )

    mode = (args.mode or "").strip().lower()
    if mode in {'1', 'rename'}:
        dealer.rename_pdfs()
    elif mode in {'2', 'png'}:
        dealer.generate_png()
    else:
        print("执行该python脚本需要一个参数：1/rename 表示重命名pdf文件，2/png 表示生成png图片")
        return

if __name__ == '__main__':
    main()
