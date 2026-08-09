# ToolBox

个人工具箱 Web UI，Flask 框架，http://127.0.0.1:5000。

## 启动

```bash
./run_ToolBox_web.sh
# 或
python app.py
```

## 环境初始化

```bash
conda env create -f environment.yml
conda activate space
```

paddle 环境用于依赖较重的 OCR 任务（如医保发票识别）。

## 功能模块

| 路由 | 功能 | 核心依赖 |
|---|---|---|
| `/api/medical-insurance` | 医保发票 PDF 重命名 + 生成 PNG | `pymupdf`, `paddleocr` |
| `/api/pdf2png` | PDF 转 PNG（兼容旧前端） | 同上 |
| `/api/clean-filenames` | 批量清理视频文件名中的特定字符串 | 纯标准库 |
| `/api/decode-qr` | 扫描图片目录解码二维码并保存结果 | `pyzbar`, `PIL` |
| `/api/sync-files` | 目录同步：备份 dir2 中 dir1 没有的文件 | 纯标准库 |
| `/api/browse` | 统一调起 macOS 原生目录/文件/保存对话框 | osascript |
| `/api/browse-dir` | 目录选择兼容旧接口 | osascript |
| `/api/browse-file-save` | 保存文件兼容旧接口 | osascript |
| `/api/open-dir` | 在 Finder 中打开指定目录 | subprocess |
| `/api/reveal-path` | 在 Finder 中定位文件；文件未生成时打开上级目录 | subprocess |
| `/api/migrate-ppt` | PPT 内容迁移：源PPT内容迁移到官方模板 | `python-pptx` |

## 注意事项

- **sync-files 会移动文件**：dir2 中 dir1 没有的文件会移到 dir2 同级的带时间戳备份目录（按文件名比对，忽略后缀）
- 所有执行类 API 返回 SSE 流式日志
- 脚本调用 `exit()` 会被 Web 模式拦截，不会终止 Flask 进程

## 环境变量

| 变量 | 默认值 |
|---|---|
| `TOOLBOX_MEDICAL_ROOT_DIR` | `~/Library/CloudStorage/OneDrive-mails.ucas.edu.cn/Medical/` |
| `TOOLBOX_SYNC_DIR1` | `/Volumes/CFA80G/DCIM/100MSDCF/` |
| `TOOLBOX_SYNC_DIR2` | `/Volumes/SanD128G/DCIM/100MSDCF/` |
| `TOOLBOX_MEDICAL_RUNTIME_ENV` | `auto`（space 优先，失败自动切换 paddle） |

## 目录结构

```
ToolBox/
├── app.py                      # Flask 主应用
├── templates/index.html        # 前端页面
├── static/
│   ├── main.js                 # 前端逻辑（ToolBoxUI 公共能力 + 工具绑定）
│   └── style.css               # 样式
├── SrC/
│   ├── pdf2png_MedicalInsurance.py # 医保发票处理（医院代码映射、OCR 识别）
│   ├── cleanFilenames.py           # 视频文件名清理（支持 .mp4/.mkv/.avi 等）
│   ├── decodeQRCode.py             # 二维码解码（pyzbar + PIL）
│   ├── syncFiles.py                # 目录同步（按文件名比对，忽略后缀）
│   └── migratePPT.py               # PPT 内容迁移（源PPT -> 模板PPT）
├── environment.yml             # conda 环境配置
└── run_ToolBox_web.sh         # 启动脚本
```

## 前端公共能力

`static/main.js` 中的 `ToolBoxUI` 是新增工具页面应优先复用的公共前端工具层：

| 方法 | 用途 |
|---|---|
| `ToolBoxUI.$(id)` | 按 id 获取 DOM 元素 |
| `ToolBoxUI.value(id)` | 获取输入框去空格后的值 |
| `ToolBoxUI.browsePath({...})` | 调用 `/api/browse` 选择目录、打开文件或保存文件 |
| `ToolBoxUI.openDirectory(path)` | 调用 `/api/open-dir` 在 Finder 中打开目录 |
| `ToolBoxUI.revealPath(path)` | 调用 `/api/reveal-path` 定位文件或打开输出目录 |
| `ToolBoxUI.bindPathFields()` | 统一绑定模板 `path_field(...)` 生成的路径输入组件 |
| `ToolBoxUI.requireValues(fields, message)` | 统一校验必填输入并组装 payload |
| `ToolBoxUI.runTask({...})` | POST JSON 并消费 SSE 流式日志 |
| `ToolBoxUI.clearLog(logId)` | 恢复日志占位内容 |
| `ToolBoxUI.bindInputCache(entries)` / `saveInputCache(entries)` | 使用 localStorage 缓存常用输入 |

新增工具前端时，优先使用 `templates/index.html` 顶部的 `path_field(...)` 宏生成路径输入组件，然后在 `main.js` 里只写该工具自己的字段映射和业务 payload。`ToolBoxUI.bindPathFields()` 会统一绑定浏览、打开目录、定位输出路径：

| 参数/属性 | 用途 |
|---|---|---|
| `picker='dir'` | 选择目录 |
| `picker='file'` + `file_types='pptx,ppt'` | 选择已有文件 |
| `picker='save'` + `default_name='output.txt'` | 选择保存文件路径 |
| `open_dir=True` | 增加“打开目录”按钮，调用 `/api/open-dir` |
| `reveal=True` | 增加“定位/打开输出目录”按钮，调用 `/api/reveal-path` |
| `btn-clear-log` | `data-log` | 清空指定日志 |

## 后端公共能力

- `/api/browse?mode=dir|file|save` 是统一的 macOS 原生选择对话框接口；旧接口 `/api/browse-dir`、`/api/browse-file-save` 仅保留兼容
- `/api/open-dir` 统一处理 Finder 打开目录
- `/api/reveal-path` 用于输出文件场景：文件存在时 Finder 定位文件，文件不存在但上级目录存在时打开上级目录
- `_sse_response(fn)` 统一把执行类工具的 stdout 转成 SSE 流式日志
- 新增执行类 API 时，优先使用 `_sse_response(task)`，前端优先使用 `ToolBoxUI.runTask`

## SSE 流式输出

执行类 API 通过 Server-Sent Events 实时推送 stdout。内部使用 `_QueueWriter` 将 `print()` 重定向到 queue，由 `_stream_worker` 后台线程消费后推送给前端。前端通过 `fetch` + `ReadableStream` 消费 SSE 数据并动态渲染日志。

## 代码要点

- `SrC/pdf2png_MedicalInsurance.py` — 医院字典 `hospital_dict` 硬编码了医保编号与医院名的映射，当前处理逻辑为：重命名时用 OCR 提取编号后匹配字典生成规范文件名
- `SrC/cleanFilenames.py` — 支持视频后缀：`.mp4 .mkv .avi .mov .flv .wmv .m4v .ts .webm`，文件名中存在目标字符串则替换为空（不是整行删除），已存在目标文件则跳过
- `SrC/decodeQRCode.py` — 每个图片只取第一个解码结果写入 output 文件，格式为 `{二维码数据左对齐60字符}{文件名}`
- `SrC/syncFiles.py` — 按 `pathlib.Path(file).stem` 比对（忽略后缀），dir2 中有而 dir1 中无的文件会按原相对路径移入新建的备份目录
- `SrC/migratePPT.py` — 逐页迁移 `.pptx`：按布局名称匹配模板布局，占位符按 idx 填充文本，非占位符形状（文本框/图片/表格）逐类型复制。前端 PPT 迁移与其他工具一样使用公共路径输入组件；执行迁移依赖 `python-pptx`，实际输入和输出都需要 `.pptx`。组合形状和图表暂不支持，会提示跳过
