import os
import pathlib
import shutil
from datetime import datetime

from toolboxLogger import get_logger


logger = get_logger("sync_files")


def iter_files(directory):
    """递归遍历目录及其子目录中的所有文件。"""
    for root, _, files in os.walk(directory):
        for filename in files:
            yield os.path.join(root, filename)


def get_filenames_without_extension(directory):
    """获取整个目录树中所有文件的文件名（不含后缀）。"""
    return {pathlib.Path(file_path).stem for file_path in iter_files(directory)}


def get_files_to_clean(reference_directory, target_directory):
    """返回目标目录树中在参考目录树里找不到同名文件的文件。"""
    reference_filenames = get_filenames_without_extension(reference_directory)
    return [
        file_path
        for file_path in iter_files(target_directory)
        if pathlib.Path(file_path).stem not in reference_filenames
    ]


def create_backup_directory(directory):
    target = pathlib.Path(directory).resolve()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = target.parent / f"{target.name}_ToolBox_backup_{timestamp}"
    suffix = 1
    while backup.exists():
        backup = target.parent / f"{target.name}_ToolBox_backup_{timestamp}_{suffix}"
        suffix += 1
    return backup


def clean_directory(dir1, dir2):
    """
    将dir2目录树中存在、但dir1目录树中不存在同名文件的文件移至备份目录。

    文件仅按不含后缀的名称比较，不考虑所在子目录和文件扩展名。

    参数:
        dir1: 参考目录路径
        dir2: 需要清理的目录路径
    """
    logger.info("开始同步目录清理: reference=%s target=%s", dir1, dir2)
    if not os.path.isdir(dir1):
        print(f"错误：目录1不存在: {dir1}")
        return None
    if not os.path.isdir(dir2):
        print(f"错误：目录2不存在: {dir2}")
        return None

    files_to_move = get_files_to_clean(dir1, dir2)
    if not files_to_move:
        print("没有需要清理的文件。")
        return None

    target_root = pathlib.Path(dir2).resolve()
    backup_root = create_backup_directory(target_root)
    print(f"发现 {len(files_to_move)} 个待清理文件。")
    print(f"文件将移动到备份目录: {backup_root}")

    moved_count = 0
    failed_count = 0
    for file_path in files_to_move:
        source = pathlib.Path(file_path).resolve()
        destination = backup_root / source.relative_to(target_root)
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            moved_count += 1
            print(f"已移至备份: {source} -> {destination}")
        except OSError as e:
            failed_count += 1
            print(f"移动文件 {source} 时出错: {e}")

    print(f"清理完成：已备份 {moved_count} 个文件，失败 {failed_count} 个。")
    print(f"备份目录: {backup_root}")
    logger.info("目录清理完成: backup=%s moved=%s failed=%s", backup_root, moved_count, failed_count)
    return str(backup_root)


def main():
    # 获取用户输入的目录路径
    # dir1 = input("请输入目录1的路径: ").strip()
    # dir2 = input("请输入目录2的路径: ").strip()
    
    dir1 = '/Volumes/CFA80G/DCIM/100MSDCF/'
    dir2 = '/Volumes/SanD128G/DCIM/100MSDCF/'
    # 确认操作
    print(
        f"\n即将递归清理目录2({dir2})中存在但目录1({dir1})中不存在的文件"
        "\n根据文件名比较，不考虑所在子目录和后缀类型"
        "\n待清理文件将移动到目录2旁的备份目录"
    )
    confirm = input("是否继续？(y/n): ").strip().lower()
    
    if confirm == 'y':
        clean_directory(dir1, dir2)
        print("\n清理完成！")
    else:
        print("\n操作已取消")

if __name__ == "__main__":
    main()
