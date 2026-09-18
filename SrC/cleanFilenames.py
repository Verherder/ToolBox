import os

from toolboxLogger import get_logger


logger = get_logger("clean_filenames")

def clean_video_filenames(directory, chars_to_remove):
    """
    遍历指定目录下的所有视频文件，删除文件名中包含的特定字符。
    :param directory: 目标目录
    :param chars_to_remove: 需要删除的字符集合
    """
    logger.info("开始清理视频文件名: directory=%s", directory)
    video_extensions = {'.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.m4v', '.ts', '.webm'}
    renamed_count = 0
    for root, dirs, files in os.walk(directory):
        for fname in files:
            ext = os.path.splitext(fname)[1].lower()
            if ext in video_extensions:
                new_name = fname
                for ch in chars_to_remove:
                    new_name = new_name.replace(ch, '')
                if new_name != fname:
                    src = os.path.join(root, fname)
                    dst = os.path.join(root, new_name)
                    # 避免覆盖已存在的文件
                    if not os.path.exists(dst):
                        os.rename(src, dst)
                        renamed_count += 1
                        print(f"Renamed: {src} -> {dst}")
                    else:
                        print(f"Skipping {src}: target file {dst} already exists.")
    logger.info("视频文件名清理完成: directory=%s renamed_count=%s", directory, renamed_count)

# 使用示例
if __name__ == "__main__":
    # 指定要处理的目录
    target_dir = "/Volumes/Data1/71-Entertainment/02-Videos/"
    # 要删除的字符集合
    special_chars = set(['[原创]', ' - 91视频_91自拍_国产自拍', '91自拍_', ' - 91视频_国产自拍', '！',
        ' - H動漫_裏番_線上看 - Hanime1.me', ' - 今日看料', '（简芥约女主）', ' - XVIDEOS.COM',
        '-美好生活,从今日开始,看见更大的世界 kanliao.one', '黑料吃瓜 - ', ' - hlcgw.com',
        ',您的私人AV影院', ' Chinese homemade video', '-肉視頻', ' - 黑料正能量'])
    clean_video_filenames(target_dir, special_chars)
