import os
import pathlib

def get_filenames_without_extension(directory):
    """获取目录下所有文件的文件名（不含后缀）"""
    filenames = set()
    for file in os.listdir(directory):
        # 使用pathlib来处理文件名，更安全和方便
        name = pathlib.Path(file).stem
        filenames.add(name)
    return filenames

def clean_directory(dir1, dir2):
    """
    删除dir2中存在但dir1中不存在的文件
    参数:
        dir1: 参考目录路径
        dir2: 需要清理的目录路径
    """
    # 确保两个目录都存在
    if not os.path.exists(dir1):
        print(f"错误：目录1不存在: {dir1}")
        return
    if not os.path.exists(dir2):
        print(f"错误：目录2不存在: {dir2}")
        return
        print("错误：目录不存在")
        return

    # 获取两个目录的文件名（不含后缀）
    dir1_files = get_filenames_without_extension(dir1)
    
    # 遍历目录2中的文件
    for file in os.listdir(dir2):
        file_path = os.path.join(dir2, file)
        # 只处理文件，跳过目录
        if os.path.isfile(file_path):
            # 获取不含后缀的文件名
            filename = pathlib.Path(file).stem
            # 如果文件名在目录1中不存在，则删除该文件
            if filename not in dir1_files:
                try:
                    os.remove(file_path)
                    print(f"已删除文件: {file}")
                except Exception as e:
                    print(f"删除文件 {file} 时出错: {str(e)}")

def main():
    # 获取用户输入的目录路径
    # dir1 = input("请输入目录1的路径: ").strip()
    # dir2 = input("请输入目录2的路径: ").strip()
    
    dir1 = '/Volumes/CFA80G/DCIM/100MSDCF/'
    dir2 = '/Volumes/SanD128G/DCIM/100MSDCF/'
    # 确认操作
    print(f"\n即将删除目录2({dir2})中存在但目录1({dir1})中不存在的文件\n根据文件名删除，不论后缀类型")
    confirm = input("是否继续？(y/n): ").strip().lower()
    
    if confirm == 'y':
        clean_directory(dir1, dir2)
        print("\n清理完成！")
    else:
        print("\n操作已取消")

if __name__ == "__main__":
    main()