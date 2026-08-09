import sys
import os
import json
import importlib
import queue
import threading
import subprocess

from flask import Flask, render_template, request, jsonify, Response, stream_with_context

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.join(APP_DIR, "SrC")
sys.path.insert(0, SCRIPTS_DIR)

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.auto_reload = True

DEFAULT_MEDICAL_ROOT_DIR = os.environ.get(
    "TOOLBOX_MEDICAL_ROOT_DIR",
    "/Users/jiaming/Library/CloudStorage/OneDrive-mails.ucas.edu.cn/Medical/",
)
DEFAULT_MEDICAL_RUNTIME_ENV = os.environ.get(
    "TOOLBOX_MEDICAL_RUNTIME_ENV",
    "auto",
).strip().lower()
DEFAULT_SYNC_DIR1 = os.environ.get(
    "TOOLBOX_SYNC_DIR1",
    "/Volumes/CFA80G/DCIM/100MSDCF/",
)
DEFAULT_SYNC_DIR2 = os.environ.get(
    "TOOLBOX_SYNC_DIR2",
    "/Volumes/SanD128G/DCIM/100MSDCF/",
)
TOOLBOX_PORT = int(os.environ.get("TOOLBOX_PORT", "5005"))


def _normalize_dir(path: str) -> str:
    normalized = path.strip()
    if not normalized.endswith("/"):
        normalized += "/"
    return normalized


@app.after_request
def add_no_cache_headers(response):
    if request.path == "/" or request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


@app.route("/", methods=["GET"])
def index():
    root_dir = _normalize_dir(DEFAULT_MEDICAL_ROOT_DIR)
    default_pdf_dir = os.path.join(root_dir, "Medical_Insurance_PDF")
    default_png_dir = os.path.join(root_dir, "Medical_Insurance_PNG")
    default_sync_dir1 = _normalize_dir(DEFAULT_SYNC_DIR1)
    default_sync_dir2 = _normalize_dir(DEFAULT_SYNC_DIR2)
    return render_template(
        "index.html",
        default_pdf_dir=default_pdf_dir,
        default_png_dir=default_png_dir,
        default_medical_runtime_env=DEFAULT_MEDICAL_RUNTIME_ENV,
        default_sync_dir1=default_sync_dir1,
        default_sync_dir2=default_sync_dir2,
    )


# ──── macOS native file / folder dialogs via osascript ──────────────────────

def _applescript_string(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _osascript(script: str) -> str:
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=120
        )
        return result.stdout.strip()
    except Exception:
        return ""


def _file_type_filters(file_types: str) -> list[str]:
    aliases = {
        "pptx": [
            "org.openxmlformats.presentationml.presentation",
            "com.microsoft.powerpoint.pptx",
            "pptx",
        ],
        "ppt": [
            "com.microsoft.powerpoint.ppt",
            "com.microsoft.powerpoint.presentation",
            "ppt",
        ],
    }

    filters: list[str] = []
    for raw_type in file_types.split(","):
        ext = raw_type.strip().lower().lstrip(".")
        if not ext:
            continue
        filters.extend(aliases.get(ext, [ext]))

    return list(dict.fromkeys(filters))


def _browse_dialog(mode: str, prompt: str = "", default: str = "", file_types: str = ""):
    if mode == "dir":
        text = prompt or "选择目录"
        path = _osascript(
            f"POSIX path of (choose folder with prompt {_applescript_string(text + '：')})"
        )
        return jsonify({"path": path.rstrip("/")})

    if mode == "file":
        text = prompt or "选择文件"
        script = f"POSIX path of (choose file with prompt {_applescript_string(text + '：')}"
        if file_types:
            filters = _file_type_filters(file_types)
            if filters:
                of_type = ", ".join(_applescript_string(item) for item in filters)
                script += f" of type {{{of_type}}}"
        script += ")"
        path = _osascript(script)
        return jsonify({"path": path.strip()})

    if mode == "save":
        text = prompt or "选择保存位置"
        name = default or "output.txt"
        path = _osascript(
            "POSIX path of (choose file name "
            f"with prompt {_applescript_string(text + '：')} "
            f"default name {_applescript_string(name)})"
        )
        return jsonify({"path": path.strip()})

    return jsonify({"error": f"未知模式: {mode}"}), 400


@app.route("/api/browse", methods=["GET"])
def browse():
    """Unified file/folder dialog: mode=dir|file|save."""
    mode = request.args.get("mode", "dir")
    prompt = request.args.get("prompt", "")
    default = request.args.get("default", "")
    file_types = request.args.get("types", "").strip()
    return _browse_dialog(mode=mode, prompt=prompt, default=default, file_types=file_types)


# Legacy endpoints (kept for backward compatibility)
@app.route("/api/browse-dir", methods=["GET"])
def browse_dir():
    prompt = request.args.get("prompt", "选择目录")
    return _browse_dialog(mode="dir", prompt=prompt)


@app.route("/api/browse-file-save", methods=["GET"])
def browse_file_save():
    prompt = request.args.get("prompt", "选择保存位置")
    default = request.args.get("default", "output.txt")
    return _browse_dialog(mode="save", prompt=prompt, default=default)


@app.route("/api/open-dir", methods=["POST"])
def open_dir():
    data = request.get_json() or {}
    path = data.get("path", "").strip()

    if not path:
        return jsonify({"error": "目录路径不能为空"}), 400

    if not os.path.isdir(path):
        return jsonify({"error": f"目录不存在: {path}"}), 400

    try:
        subprocess.Popen(["open", path])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": f"打开目录失败: {e}"}), 500


@app.route("/api/reveal-path", methods=["POST"])
def reveal_path():
    data = request.get_json() or {}
    raw_path = data.get("path", "").strip()

    if not raw_path:
        return jsonify({"error": "路径不能为空"}), 400

    path = os.path.abspath(os.path.expanduser(raw_path))

    if os.path.exists(path):
        try:
            subprocess.Popen(["open", "-R", path])
            return jsonify({"ok": True})
        except Exception as e:
            return jsonify({"error": f"定位路径失败: {e}"}), 500

    parent_dir = os.path.dirname(path)
    if not parent_dir or not os.path.isdir(parent_dir):
        return jsonify({"error": f"路径或上级目录不存在: {path}"}), 400

    try:
        subprocess.Popen(["open", parent_dir])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": f"打开上级目录失败: {e}"}), 500


# ──── Shared streaming helpers ───────────────────────────────────────────────

class _QueueWriter:
    """Redirects print() / sys.stdout to a queue so SSE can stream it."""
    def __init__(self, q: queue.Queue):
        self._q = q

    def write(self, text: str):
        if text:
            self._q.put({"output": text})

    def flush(self):
        pass


def _stream_worker(fn, output_queue: queue.Queue):
    old_stdout = sys.stdout
    sys.stdout = _QueueWriter(output_queue)
    try:
        result = fn()
        done_message = {"done": True}
        if result is not None:
            done_message["result"] = result
        output_queue.put(done_message)
    except SystemExit:
        output_queue.put({"output": "\n[提示] 脚本调用了 exit()，已在 Web 模式下拦截。\n"})
        output_queue.put({"done": True})
    except Exception as e:
        output_queue.put({"output": f"\n[错误] {e}\n"})
        output_queue.put({"done": True, "error": str(e)})
    finally:
        sys.stdout = old_stdout


def _sse_response(fn):
    """Run *fn* in a background thread; stream its stdout as Server-Sent Events."""
    output_queue: queue.Queue = queue.Queue()
    thread = threading.Thread(
        target=_stream_worker, args=(fn, output_queue), daemon=True
    )
    thread.start()

    def generate():
        while True:
            item = output_queue.get()
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
            if item.get("done"):
                break

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ──── Medical Invoice: Rename PDF / Generate PNG ─────────────────────────────

def _run_medical_in_current_env(action: str, pdf_dir: str, png_dir: str):
    from pdf2png_MedicalInsurance import MedicalInsuranceInvoiceDeal

    dealer = MedicalInsuranceInvoiceDeal(
        root_dir=_normalize_dir(DEFAULT_MEDICAL_ROOT_DIR),
        pdf_dir=pdf_dir,
        pic_dir=png_dir,
    )
    if action == "rename":
        dealer.rename_pdfs()
    else:
        dealer.generate_png()


def _run_medical_in_paddle_env(action: str, pdf_dir: str, png_dir: str):
    mode_arg = "1" if action == "rename" else "2"
    script_path = os.path.join(SCRIPTS_DIR, "pdf2png_MedicalInsurance.py")
    cmd = [
        "mamba", "run", "-n", "paddle",
        "python", script_path, mode_arg,
        "--root-dir", _normalize_dir(DEFAULT_MEDICAL_ROOT_DIR),
        "--pdf-dir", pdf_dir,
        "--png-dir", png_dir,
    ]
    print("[信息] 使用 paddle 环境执行医保脚本")
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert process.stdout is not None
    for line in process.stdout:
        print(line, end="")
    return_code = process.wait()
    if return_code != 0:
        raise RuntimeError(f"paddle 环境子进程执行失败，退出码: {return_code}")


def _run_medical_insurance(action: str, pdf_dir: str, png_dir: str, runtime_env: str):
    if action not in {"rename", "png"}:
        return jsonify({"error": "无效操作，请使用 rename 或 png"}), 400

    runtime_env = (runtime_env or DEFAULT_MEDICAL_RUNTIME_ENV).strip().lower()
    if runtime_env not in {"auto", "current", "space", "paddle"}:
        return jsonify({"error": "无效运行环境，请使用 auto/current/space/paddle"}), 400

    if not pdf_dir or not png_dir:
        return jsonify({"error": "请填写 PDF 目录和 PNG 目录"}), 400

    pdf_dir = _normalize_dir(pdf_dir)
    png_dir = _normalize_dir(png_dir)

    def task():
        if runtime_env in {"current", "space"}:
            print("[信息] 使用当前环境执行医保脚本")
            _run_medical_in_current_env(action=action, pdf_dir=pdf_dir, png_dir=png_dir)
            return

        if runtime_env == "paddle":
            _run_medical_in_paddle_env(action=action, pdf_dir=pdf_dir, png_dir=png_dir)
            return

        # auto: 先试当前环境（space），缺依赖时自动切到 paddle
        try:
            print("[信息] 自动模式：优先使用当前环境执行")
            _run_medical_in_current_env(action=action, pdf_dir=pdf_dir, png_dir=png_dir)
        except (ModuleNotFoundError, ImportError) as e:
            print(f"[信息] 当前环境缺少依赖，自动切换到 paddle 环境。详情: {e}")
            _run_medical_in_paddle_env(action=action, pdf_dir=pdf_dir, png_dir=png_dir)

    return _sse_response(task)


@app.route("/api/medical-insurance", methods=["POST"])
def run_medical_insurance_task():
    data = request.get_json() or {}
    action = data.get("action", "").strip()
    runtime_env = data.get("runtime_env", DEFAULT_MEDICAL_RUNTIME_ENV)
    pdf_dir = data.get("pdf_dir", "").strip() or os.path.join(
        _normalize_dir(DEFAULT_MEDICAL_ROOT_DIR), "Medical_Insurance_PDF"
    )
    png_dir = data.get("png_dir", "").strip() or os.path.join(
        _normalize_dir(DEFAULT_MEDICAL_ROOT_DIR), "Medical_Insurance_PNG"
    )
    return _run_medical_insurance(
        action=action,
        pdf_dir=pdf_dir,
        png_dir=png_dir,
        runtime_env=runtime_env,
    )


@app.route("/api/pdf2png", methods=["POST"])
def run_pdf2png():
    """Backward-compatible endpoint for existing frontend calls."""
    data = request.get_json() or {}
    pdf_dir = data.get("pdf_dir", "").strip() or os.path.join(
        _normalize_dir(DEFAULT_MEDICAL_ROOT_DIR), "Medical_Insurance_PDF"
    )
    png_dir = data.get("png_dir", "").strip() or os.path.join(
        _normalize_dir(DEFAULT_MEDICAL_ROOT_DIR), "Medical_Insurance_PNG"
    )
    runtime_env = data.get("runtime_env", DEFAULT_MEDICAL_RUNTIME_ENV)
    return _run_medical_insurance(
        action="png",
        pdf_dir=pdf_dir,
        png_dir=png_dir,
        runtime_env=runtime_env,
    )


# ──── Clean Video Filenames ──────────────────────────────────────────────────

@app.route("/api/clean-filenames", methods=["POST"])
def run_clean_filenames():
    data = request.get_json()
    target_dir = data.get("target_dir", "").strip()
    raw_chars = data.get("chars", "").strip()

    if not target_dir:
        return jsonify({"error": "请填写目标目录"}), 400

    chars_to_remove = set(line for line in raw_chars.splitlines() if line)

    def task():
        from cleanFilenames import clean_video_filenames
        clean_video_filenames(target_dir, chars_to_remove)
        print("\n所有视频文件处理完成。")

    return _sse_response(task)


# ──── Decode QR Code ─────────────────────────────────────────────────────────

@app.route("/api/decode-qr", methods=["POST"])
def run_decode_qr():
    data = request.get_json()
    input_dir = data.get("input_dir", "").strip()
    output_file = data.get("output_file", "").strip()

    if not input_dir or not output_file:
        return jsonify({"error": "请填写图片目录和输出文件路径"}), 400

    def task():
        from decodeQRCode import process_images
        process_images(input_dir, output_file)
        print("\n二维码解码完成。")

    return _sse_response(task)


@app.route("/api/migrate-ppt", methods=["POST"])
def run_migrate_ppt():
    data = request.get_json() or {}
    source_path = data.get("source_path", "").strip()
    template_path = data.get("template_path", "").strip()
    output_path = data.get("output_path", "").strip()

    if not source_path or not template_path or not output_path:
        return jsonify({"error": "请填写源PPT、模板PPT和输出路径"}), 400

    for label, path, must_exist in (
        ("源PPT", source_path, True),
        ("模板PPT", template_path, True),
        ("输出路径", output_path, False),
    ):
        ext = os.path.splitext(path)[1].lower()
        if ext != ".pptx":
            return jsonify({"error": f"{label}必须是 .pptx 文件"}), 400
        if must_exist and not os.path.isfile(path):
            return jsonify({"error": f"{label}不存在: {path}"}), 400

    source_abs = os.path.abspath(os.path.expanduser(source_path))
    template_abs = os.path.abspath(os.path.expanduser(template_path))
    output_abs = os.path.abspath(os.path.expanduser(output_path))
    if output_abs in {source_abs, template_abs}:
        return jsonify({"error": "输出路径不能覆盖源PPT或模板PPT"}), 400

    def task():
        try:
            from migratePPT import migrate_ppt
        except ModuleNotFoundError as e:
            if e.name == "pptx":
                raise RuntimeError("缺少 python-pptx 依赖，请先按 environment.yml 安装环境") from e
            raise
        migrate_ppt(source_path, template_path, output_path)

    return _sse_response(task)


# ──── Sync Files ─────────────────────────────────────────────────────────────

@app.route("/api/sync-files", methods=["POST"])
def run_sync_files():
    data = request.get_json()
    dir1 = data.get("dir1", "").strip()
    dir2 = data.get("dir2", "").strip()

    if not dir1 or not dir2:
        return jsonify({"error": "请填写两个目录路径"}), 400

    def task():
        import syncFiles
        importlib.reload(syncFiles)
        backup_dir = syncFiles.clean_directory(dir1, dir2)
        print("\n清理完成！")
        return {"backup_dir": backup_dir}

    return _sse_response(task)


# ──── Entry point ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print(f"ToolBox Web UI 启动中 -> http://127.0.0.1:{TOOLBOX_PORT}")
    app.run(
        host="127.0.0.1",
        debug=False,
        use_reloader=False,
        port=TOOLBOX_PORT,
        threaded=True,
    )
