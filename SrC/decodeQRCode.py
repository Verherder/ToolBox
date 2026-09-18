import os
from pyzbar.pyzbar import decode
from PIL import Image

from toolboxLogger import get_logger


logger = get_logger("decode_qr")

def process_images(input_dir, output_file):
    """
    从指定目录读取图片，识别其中的二维码，并将文件名和二维码信息保存到文本文件中。
    
    :param input_dir: 包含图片的目录路径
    :param output_file: 保存结果的文本文件路径
    """
    logger.info("开始二维码解码: input_dir=%s output=%s", input_dir, output_file)
    processed_count = 0
    decoded_count = 0
    # 打开输出文件
    with open(output_file, 'w') as f:
        # 遍历输入目录中的所有文件
        for filename in os.listdir(input_dir):
            if filename.lower().endswith(('.png', '.jpg', '.jpeg')):
                processed_count += 1
                # 构建图片的完整路径
                image_path = os.path.join(input_dir, filename)
                # 打开图片
                image = Image.open(image_path)
                # 解码二维码
                decoded_objects = decode(image)
                # 检查是否找到二维码
                if decoded_objects:
                    decoded_count += 1
                    # 获取二维码中的数据
                    data = decoded_objects[0].data.decode('utf-8')
                    # 写入文件名和二维码信息
                    f.write(f"{data.ljust(60)}{filename}\n")
                else:
                    # 如果没有找到二维码，写入提示信息和文件名
                    f.write(f"{'No QR code found'.ljust(80)}{filename}\n")
    logger.info("二维码解码完成: processed=%s decoded=%s output=%s", processed_count, decoded_count, output_file)

# 输入目录和输出文件路径
input_directory = '/Users/jiaming/Library/CloudStorage/OneDrive-mails.ucas.edu.cn/Personal/Invoices/Medical_Insurance_PNG'

output_text_file = '/Users/jiaming/Library/CloudStorage/OneDrive-mails.ucas.edu.cn/Personal/Invoices/output.txt'

# 调用函数处理图片
process_images(input_directory, output_text_file)
