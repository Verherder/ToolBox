import sys
import os
import json
import importlib
import queue
import re
import signal
import threading
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from flask import Flask, render_template, request, jsonify, Response, send_file, stream_with_context

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(APP_DIR, "src")
TEXT_RECOGNITION_SCRIPT = os.path.join(SRC_DIR, "textRecognition.py")
MEDICAL_CONFIG_PATH = Path(SRC_DIR) / "config" / "hospital_mappings.json"
DEFAULT_PADDLE_PYTHON = os.path.expanduser(
    os.environ.get("TOOLBOX_PADDLE_PYTHON", "~/miniforge3/envs/paddle/bin/python")
)
sys.path.insert(0, SRC_DIR)

from toolboxLogger import get_logger, log_stream_output


logger = get_logger("web")
_medical_process_lock = threading.Lock()
_medical_process = None
_medical_stop_requested = False
_MEDICAL_RECORD_FILENAME_PATTERN = re.compile(
    r"^((?:\d{8}|\d{4}-\d{2}-\d{2}))_([^_]+)_([^_]+)"
    r"(?:_(处方|检查申请单|检验申请报告单|检验报告单|检查报告单)"
    r"(?:_((?!\d+$)[^_]+))?)?(?:_(\d+))?$"
)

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


def _has_medical_record_filename(path: Path) -> bool:
    """判断文件名是否已符合“就诊日期_医院_科室”命名规范。"""
    match = _MEDICAL_RECORD_FILENAME_PATTERN.fullmatch(path.stem)
    if not match:
        return False
    if match.group(4) == "检验报告单" and not match.group(5):
        return False
    if match.group(4) == "检验报告单" and match.group(5) == "检测结果":
        return False
    try:
        date_format = "%Y-%m-%d" if "-" in match.group(1) else "%Y%m%d"
        datetime.strptime(match.group(1), date_format)
    except ValueError:
        return False
    return True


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
    default_record_dir = os.path.join(root_dir, "病历")
    default_sync_dir1 = _normalize_dir(DEFAULT_SYNC_DIR1)
    default_sync_dir2 = _normalize_dir(DEFAULT_SYNC_DIR2)
    return render_template(
        "index.html",
        default_pdf_dir=default_pdf_dir,
        default_png_dir=default_png_dir,
        default_record_dir=default_record_dir,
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

    if mode == "files":
        text = prompt or "选择文件"
        script = f"set selectedFiles to choose file with prompt {_applescript_string(text + '：')} with multiple selections allowed"
        if file_types:
            filters = _file_type_filters(file_types)
            if filters:
                of_type = ", ".join(_applescript_string(item) for item in filters)
                script = f"set selectedFiles to choose file with prompt {_applescript_string(text + '：')} of type {{{of_type}}} with multiple selections allowed"
        script += "\nset outputPaths to {}\nrepeat with selectedFile in selectedFiles\nset end of outputPaths to POSIX path of selectedFile\nend repeat\nset AppleScript's text item delimiters to linefeed\nreturn outputPaths as text"
        output = _osascript(script)
        return jsonify({"paths": [path for path in output.splitlines() if path.strip()]})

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
    """Unified file/folder dialog: mode=dir|file|files|save."""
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
            log_stream_output(text)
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
        logger.warning("任务调用 exit()，已在 Web 模式下拦截")
        output_queue.put({"output": "\n[提示] 脚本调用了 exit()，已在 Web 模式下拦截。\n"})
        output_queue.put({"done": True})
    except Exception as e:
        logger.exception("任务执行失败")
        output_queue.put({"output": f"\n[错误] {e}\n"})
        output_queue.put({"done": True, "error": str(e)})
    finally:
        sys.stdout = old_stdout


def _sse_response(fn):
    """Run *fn* in a background thread; stream its stdout as Server-Sent Events."""
    logger.info("开始执行流式任务: %s", getattr(fn, "__name__", "task"))
    output_queue: queue.Queue = queue.Queue()
    thread = threading.Thread(
        target=_stream_worker, args=(fn, output_queue), daemon=True
    )
    thread.start()

    def generate():
        while True:
            try:
                item = output_queue.get(timeout=0.5)
            except queue.Empty:
                yield ": heartbeat\n\n"
                continue
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
            if item.get("done"):
                break

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ──── Medical Invoice: Rename PDF / Generate PNG ─────────────────────────────

def _ensure_current_medical_runtime():
    try:
        import paddle  # noqa: F401
        import paddleocr  # noqa: F401
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError(
            "当前环境缺少医保 OCR 依赖 paddle，请切换到 paddle 环境"
        ) from exc


def _run_medical_in_current_env(action: str, pdf_dir: str, png_dir: str, record_dir: str):
    _ensure_current_medical_runtime()
    from pdf2png_MedicalInsurance import MedicalInsuranceInvoiceDeal

    dealer = MedicalInsuranceInvoiceDeal(
        root_dir=_normalize_dir(DEFAULT_MEDICAL_ROOT_DIR),
        pdf_dir=pdf_dir,
        pic_dir=png_dir,
        record_dir=record_dir,
    )
    if action == "rename":
        dealer.rename_pdfs()
    else:
        dealer.generate_png()


def _run_medical_in_paddle_env(action: str, pdf_dir: str, png_dir: str, record_dir: str):
    global _medical_process, _medical_stop_requested
    mode_arg = "1" if action == "rename" else "2"
    script_path = os.path.join(SRC_DIR, "pdf2png_MedicalInsurance.py")
    if os.path.isfile(DEFAULT_PADDLE_PYTHON):
        cmd = [DEFAULT_PADDLE_PYTHON, "-u", script_path, mode_arg]
    else:
        cmd = [
            "mamba", "run", "--attach", "stdout", "--attach", "stderr", "-n", "paddle",
            "python", "-u", script_path, mode_arg,
        ]
    cmd.extend([
        "--root-dir", _normalize_dir(DEFAULT_MEDICAL_ROOT_DIR),
        "--pdf-dir", pdf_dir,
        "--png-dir", png_dir,
        "--record-dir", record_dir,
    ])
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        start_new_session=True,
    )
    with _medical_process_lock:
        _medical_process = process
        _medical_stop_requested = False
    assert process.stdout is not None
    try:
        for line in process.stdout:
            print(line, end="")
        return_code = process.wait()
        with _medical_process_lock:
            stopped = _medical_stop_requested
        if stopped:
            print("[停止] 医疗 PDF 处理已停止。")
            return
        if return_code != 0:
            raise RuntimeError(f"paddle 环境子进程执行失败，退出码: {return_code}")
    finally:
        with _medical_process_lock:
            if _medical_process is process:
                _medical_process = None
                _medical_stop_requested = False


@app.route("/api/medical-insurance/stop", methods=["POST"])
def stop_medical_insurance():
    global _medical_stop_requested
    with _medical_process_lock:
        process = _medical_process
        if process is None or process.poll() is not None:
            return jsonify({"stopped": False, "message": "当前没有正在运行的医疗 PDF 任务"}), 409
        _medical_stop_requested = True
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return jsonify({"stopped": False, "message": "医疗 PDF 任务已经结束"}), 409
    return jsonify({"stopped": True, "message": "正在停止医疗 PDF 任务"})


def _run_medical_insurance(action: str, pdf_dir: str, png_dir: str, record_dir: str, runtime_env: str):
    if action not in {"rename", "png"}:
        return jsonify({"error": "无效操作，请使用 rename 或 png"}), 400

    runtime_env = (runtime_env or DEFAULT_MEDICAL_RUNTIME_ENV).strip().lower()
    if runtime_env not in {"auto", "current", "space", "paddle"}:
        return jsonify({"error": "无效运行环境，请使用 auto/current/space/paddle"}), 400

    if not pdf_dir or not png_dir or not record_dir:
        return jsonify({"error": "请填写 PDF 目录、PNG 目录和病历目录"}), 400

    pdf_dir = _normalize_dir(pdf_dir)
    png_dir = _normalize_dir(png_dir)
    record_dir = _normalize_dir(record_dir)

    def task():
        if runtime_env in {"current", "space"}:
            print("[信息] 使用当前环境执行医保脚本")
            _run_medical_in_current_env(action=action, pdf_dir=pdf_dir, png_dir=png_dir, record_dir=record_dir)
            return

        if runtime_env == "paddle":
            _run_medical_in_paddle_env(action=action, pdf_dir=pdf_dir, png_dir=png_dir, record_dir=record_dir)
            return

        # auto: 先试当前环境（space），缺依赖时自动切到 paddle
        try:
            _ensure_current_medical_runtime()
            print("[信息] 自动模式：优先使用当前环境执行")
            _run_medical_in_current_env(action=action, pdf_dir=pdf_dir, png_dir=png_dir, record_dir=record_dir)
        except (ModuleNotFoundError, ImportError) as e:
            print(f"[信息] 当前环境缺少依赖，自动切换到 paddle 环境。详情: {e}")
            _run_medical_in_paddle_env(action=action, pdf_dir=pdf_dir, png_dir=png_dir, record_dir=record_dir)

    return _sse_response(task)


@app.route("/api/sum-medical-invoices", methods=["POST"])
def sum_medical_invoices():
    data = request.get_json() or {}
    raw_paths = data.get("paths", [])
    if isinstance(raw_paths, str):
        raw_paths = raw_paths.splitlines()
    if not isinstance(raw_paths, list):
        return jsonify({"error": "发票文件列表格式无效"}), 400

    from decimal import Decimal, InvalidOperation

    details = []
    skipped = []
    total = Decimal("0")
    personal_total = Decimal("0")
    for raw_path in raw_paths:
        path = Path(os.path.abspath(os.path.expanduser(str(raw_path).strip())))
        if not path.name:
            continue
        fields = path.stem.split("_")
        if len(fields) < 4:
            skipped.append({"path": str(path), "reason": "文件名缺少第三或第四个金额字段"})
            continue
        try:
            amount = Decimal(fields[2].replace(",", ""))
        except InvalidOperation:
            skipped.append({"path": str(path), "reason": f"第三个字段不是金额: {fields[2]}"})
            continue
        try:
            personal_amount = Decimal(fields[3].replace(",", ""))
        except InvalidOperation:
            skipped.append({"path": str(path), "reason": f"第四个字段不是金额: {fields[3]}"})
            continue
        total += amount
        personal_total += personal_amount
        details.append({
            "path": str(path),
            "name": path.name,
            "amount": str(amount),
            "personal_amount": str(personal_amount),
        })

    return jsonify({
        "count": len(details),
        "total": str(total),
        "personal_total": str(personal_total),
        "details": details,
        "skipped": skipped,
    })


def _run_text_recognition_in_paddle(
    input_path: str | list[str],
    profile: str,
    output_path: str = "",
    metadata_path: str = "",
    batch_metadata_path: str = "",
    pdf_max_dimension: int | None = None,
    progress_offset: int = 0,
    progress_total: int = 0,
    check: bool = True,
) -> int:
    input_paths = [input_path] if isinstance(input_path, str) else input_path
    if os.path.isfile(DEFAULT_PADDLE_PYTHON):
        cmd = [DEFAULT_PADDLE_PYTHON, "-u", TEXT_RECOGNITION_SCRIPT, "--profile", profile]
        runtime_description = DEFAULT_PADDLE_PYTHON
    else:
        cmd = [
            "mamba", "run", "--attach", "stdout", "--attach", "stderr", "-n", "paddle",
            "python", "-u", TEXT_RECOGNITION_SCRIPT, "--profile", profile,
        ]
        runtime_description = "mamba:paddle"
    for path in input_paths:
        cmd.extend(("--input", path))
    if output_path:
        cmd.extend(("--output", output_path))
    if metadata_path:
        cmd.extend(("--metadata-output", metadata_path))
    if batch_metadata_path:
        cmd.extend(("--batch-metadata-output", batch_metadata_path))
    if pdf_max_dimension:
        cmd.extend(("--pdf-max-dimension", str(pdf_max_dimension)))
    if progress_offset:
        cmd.extend(("--progress-offset", str(progress_offset)))
    if progress_total:
        cmd.extend(("--progress-total", str(progress_total)))

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert process.stdout is not None
    for line in process.stdout:
        if line.startswith("Creating model:"):
            continue
        print(line, end="")
    return_code = process.wait()
    if return_code != 0 and check:
        raise RuntimeError(f"文字识别组件执行失败，退出码: {return_code}")
    return return_code


def _recognize_visit_metadata_in_paddle(input_path: str):
    result = _recognize_visit_metadata_batch_in_paddle([Path(input_path)])[Path(input_path)]
    if isinstance(result, Exception):
        raise result
    return result


def _run_visit_metadata_batch(
    input_paths: list[Path],
    *,
    pdf_max_dimension: int | None = None,
    progress_offset: int = 0,
    progress_total: int = 0,
) -> tuple[int, dict[Path, object | Exception]]:
    from textRecognition import VisitMetadata

    metadata_file, metadata_path = tempfile.mkstemp(suffix=".json")
    os.close(metadata_file)
    try:
        return_code = _run_text_recognition_in_paddle(
            [str(path) for path in input_paths],
            "medical-record",
            batch_metadata_path=metadata_path,
            pdf_max_dimension=pdf_max_dimension,
            progress_offset=progress_offset,
            progress_total=progress_total,
            check=False,
        )
        results: dict[Path, object | Exception] = {}
        try:
            with open(metadata_path, encoding="utf-8") as file:
                items = json.load(file)
        except (OSError, json.JSONDecodeError):
            items = []
        for item in items:
            source_path = Path(item["input_path"])
            if "metadata" in item:
                results[source_path] = VisitMetadata(**item["metadata"])
            else:
                results[source_path] = RuntimeError(
                    item.get("error", "未识别到完整就诊信息")
                )
        return return_code, results
    finally:
        if os.path.exists(metadata_path):
            os.unlink(metadata_path)


def _recognize_visit_metadata_batch_in_paddle(input_paths: list[Path]) -> dict[Path, object | Exception]:
    results: dict[Path, object | Exception] = {}
    pending = list(input_paths)
    total = len(input_paths)
    while pending:
        return_code, partial_results = _run_visit_metadata_batch(
            pending,
            progress_offset=len(results),
            progress_total=total,
        )
        results.update(partial_results)
        unresolved = [path for path in pending if path not in results]
        if return_code == 0:
            for path in unresolved:
                results[path] = RuntimeError("文字识别组件未返回此文件的结果")
            break
        if not unresolved:
            break
        is_native_crash = return_code < 0 or return_code >= 128
        if not is_native_crash:
            for path in unresolved:
                results[path] = RuntimeError(
                    f"文字识别组件异常退出，退出码: {return_code}"
                )
            break

        failed_path = unresolved[0]
        signal_number = -return_code if return_code < 0 else return_code - 128
        print(
            f"[警告] OCR 原生进程在处理 {failed_path.name} 时异常退出"
            f"（退出码 {return_code}，信号 {signal_number}），开始降低 PDF 分辨率重试"
        )
        retry_code = return_code
        retry_results = {}
        for max_dimension in (1100, 900, 750):
            print(f"[信息] 使用最长边 {max_dimension} 像素重试: {failed_path.name}")
            retry_code, retry_results = _run_visit_metadata_batch(
                [failed_path],
                pdf_max_dimension=max_dimension,
                progress_offset=len(results),
                progress_total=total,
            )
            if failed_path in retry_results:
                results[failed_path] = retry_results[failed_path]
                break
        if failed_path not in results:
            results[failed_path] = RuntimeError(
                f"OCR 多级降分辨率重试仍异常退出，退出码: {retry_code}"
            )
            print(f"[跳过] {failed_path}: {results[failed_path]}")
            print(f"[进度] {len(results)}/{total}")
        pending = unresolved[1:]
    return results


def _rename_medical_record_file(input_path: str) -> tuple[Path, object]:
    from textRecognition import output_path_for_medical_record

    metadata = _recognize_visit_metadata_in_paddle(input_path)
    output_path = output_path_for_medical_record(input_path, metadata)
    if output_path != Path(input_path):
        os.replace(input_path, output_path)
    return output_path, metadata


def _rename_medical_record_file_with_metadata(input_path: Path, metadata: object) -> Path:
    from textRecognition import output_path_for_medical_record

    output_path = output_path_for_medical_record(input_path, metadata)
    if output_path != input_path:
        os.replace(input_path, output_path)
    return output_path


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
    record_dir = data.get("record_dir", "").strip() or os.path.join(
        _normalize_dir(DEFAULT_MEDICAL_ROOT_DIR), "病历"
    )
    return _run_medical_insurance(
        action=action,
        pdf_dir=pdf_dir,
        png_dir=png_dir,
        record_dir=record_dir,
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
    record_dir = data.get("record_dir", "").strip() or os.path.join(
        _normalize_dir(DEFAULT_MEDICAL_ROOT_DIR), "病历"
    )
    runtime_env = data.get("runtime_env", DEFAULT_MEDICAL_RUNTIME_ENV)
    return _run_medical_insurance(
        action="png",
        pdf_dir=pdf_dir,
        png_dir=png_dir,
        record_dir=record_dir,
        runtime_env=runtime_env,
    )


@app.route("/api/medical-config", methods=["GET", "POST"])
def medical_config():
    if request.method == "GET":
        try:
            config = json.loads(MEDICAL_CONFIG_PATH.read_text(encoding="utf-8"))
            mappings = config.get("outpatient_hospitals", {})
            if not isinstance(mappings, dict):
                raise ValueError("outpatient_hospitals 必须是对象")
            return jsonify({"outpatient_hospitals": mappings})
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.exception("读取医疗配置失败")
            return jsonify({"error": f"读取医疗配置失败: {exc}"}), 500

    data = request.get_json() or {}
    mappings = data.get("outpatient_hospitals")
    if not isinstance(mappings, dict):
        return jsonify({"error": "门诊号映射必须是对象"}), 400
    normalized = {}
    for raw_number, raw_hospital in mappings.items():
        number = str(raw_number).strip()
        hospital = str(raw_hospital).strip()
        if not number or not hospital:
            return jsonify({"error": "门诊号和医院名称不能为空"}), 400
        if number in normalized:
            return jsonify({"error": f"门诊号重复: {number}"}), 400
        normalized[number] = hospital

    config = {"outpatient_hospitals": normalized}
    temporary_path = MEDICAL_CONFIG_PATH.with_suffix(".json.tmp")
    try:
        temporary_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary_path, MEDICAL_CONFIG_PATH)
        logger.info("医疗配置已更新: mappings=%s", len(normalized))
        return jsonify({"ok": True, "outpatient_hospitals": normalized})
    except OSError as exc:
        if temporary_path.exists():
            temporary_path.unlink()
        logger.exception("保存医疗配置失败")
        return jsonify({"error": f"保存医疗配置失败: {exc}"}), 500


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


# ──── Text Recognition ──────────────────────────────────────────────────────

@app.route("/api/recognize-text", methods=["POST"])
def run_text_recognition():
    data = request.get_json() or {}
    input_path = data.get("input_path", "").strip()
    output_path = data.get("output_path", "").strip()
    profile = data.get("profile", "general").strip()

    if not input_path or not output_path:
        return jsonify({"error": "请填写输入图片/PDF 和识别结果输出路径"}), 400
    from textRecognition import PROFILE_LABELS
    if profile not in PROFILE_LABELS:
        return jsonify({"error": f"未知识别配置: {profile}"}), 400

    input_path = os.path.abspath(os.path.expanduser(input_path))
    output_path = os.path.abspath(os.path.expanduser(output_path))
    if not os.path.isfile(input_path):
        return jsonify({"error": f"输入文件不存在: {input_path}"}), 400

    def task():
        _run_text_recognition_in_paddle(input_path, profile, output_path=output_path)
        return {"output_path": output_path}

    return _sse_response(task)


# ──── Document Scanner ──────────────────────────────────────────────────────

@app.route("/api/document-preview", methods=["GET"])
def document_preview():
    input_path = request.args.get("path", "").strip()
    if not input_path:
        return jsonify({"error": "缺少图片路径"}), 400
    path = Path(os.path.abspath(os.path.expanduser(input_path)))
    if not path.is_file():
        return jsonify({"error": f"图片不存在: {path}"}), 404
    if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".bmp"}:
        return jsonify({"error": "手动校正只支持图片文件"}), 400
    return send_file(path)

def _run_document_batch(source: Path, output_dir: str, border_trim_pixels: int, filter_mode: str, operation: str):
    try:
        from documentScanner import (
            SUPPORTED_IMAGE_EXTENSIONS,
            correct_document_image,
            extract_document,
            output_path_for_document,
            repair_document_borders,
            scan_document_image,
        )
    except ModuleNotFoundError as e:
        if e.name == "cv2":
            raise RuntimeError("缺少 OpenCV 依赖，请先按 environment.yml 安装环境") from e
        raise

    suffixes = {"extract": "_scanned", "correct": "_corrected", "scan": "_scan", "repair": "_border_fixed"}
    suffix = suffixes[operation]
    processor = {"extract": extract_document, "correct": correct_document_image, "scan": scan_document_image, "repair": repair_document_borders}[operation]
    if source.is_file():
        inputs = [(source, Path(""))]
    else:
        inputs = [
            (path, path.relative_to(source).parent)
            for path in sorted(source.rglob("*"))
            if path.is_file()
            and path.suffix.lower() in SUPPORTED_IMAGE_EXTENSIONS
            and not path.stem.endswith(suffix)
        ]
    if not inputs:
        raise ValueError("输入目录中没有支持的图片文件")

    Path(output_dir).mkdir(parents=True, exist_ok=True)
    results = []
    for index, (image_path, relative_parent) in enumerate(inputs, start=1):
        destination = output_path_for_document(image_path, output_dir, relative_parent, suffix=suffix)
        destination.parent.mkdir(parents=True, exist_ok=True)
        print(f"[处理 {index}/{len(inputs)}] {image_path}", flush=True)
        try:
            result = processor(image_path, destination, border_trim_pixels=border_trim_pixels, filter_mode=filter_mode) if operation != "repair" else processor(image_path, destination, border_trim_pixels=border_trim_pixels)
            results.append(result)
            print(f"[完成] {image_path.name} -> {result.output_path}（{result.filter_mode}）", flush=True)
        except Exception as exc:
            print(f"[跳过] {image_path.name}: {exc}", flush=True)

    print(f"[完成] 文档处理结束，成功 {len(results)}/{len(inputs)} 个", flush=True)
    return {
        "output_dir": output_dir,
        "processed_count": len(results),
        "total_count": len(inputs),
        "output_paths": [str(result.output_path) for result in results],
    }

@app.route("/api/extract-document", methods=["POST"])
def run_document_scanner():
    data = request.get_json() or {}
    input_path = data.get("input_path", "").strip()
    output_dir = data.get("output_dir", "").strip()
    filter_mode = data.get("filter_mode", "auto").strip().lower()
    try:
        border_trim_pixels = int(data.get("border_trim_pixels", 20))
    except (TypeError, ValueError):
        return jsonify({"error": "黑边处理像素必须是整数"}), 400

    if not input_path or not output_dir:
        return jsonify({"error": "请填写图片/目录路径和输出目录"}), 400

    input_path = os.path.abspath(os.path.expanduser(input_path))
    output_dir = os.path.abspath(os.path.expanduser(output_dir))
    source = Path(input_path)
    if not source.is_file() and not source.is_dir():
        return jsonify({"error": f"输入图片或目录不存在: {input_path}"}), 400
    if os.path.exists(output_dir) and not os.path.isdir(output_dir):
        return jsonify({"error": f"输出路径不是目录: {output_dir}"}), 400
    if not 0 <= border_trim_pixels <= 200:
        return jsonify({"error": "黑边处理像素必须在 0 到 200 之间"}), 400
    if filter_mode not in {"auto", "black-white", "color"}:
        return jsonify({"error": "校正模式必须是 auto、black-white 或 color"}), 400

    def task():
        return _run_document_batch(source, output_dir, border_trim_pixels, filter_mode, "extract")

    return _sse_response(task)


@app.route("/api/correct-document", methods=["POST"])
def run_document_correction():
    data = request.get_json() or {}
    input_path = data.get("input_path", "").strip()
    output_dir = data.get("output_dir", "").strip()
    filter_mode = data.get("filter_mode", "auto").strip().lower()
    try:
        border_trim_pixels = int(data.get("border_trim_pixels", 20))
    except (TypeError, ValueError):
        return jsonify({"error": "黑边处理像素必须是整数"}), 400
    if not input_path or not output_dir:
        return jsonify({"error": "请填写待校正图片/目录和输出目录"}), 400

    source = Path(os.path.abspath(os.path.expanduser(input_path)))
    output_dir = os.path.abspath(os.path.expanduser(output_dir))
    if not source.is_file() and not source.is_dir():
        return jsonify({"error": f"输入图片或目录不存在: {source}"}), 400
    if os.path.exists(output_dir) and not os.path.isdir(output_dir):
        return jsonify({"error": f"输出路径不是目录: {output_dir}"}), 400
    if not 0 <= border_trim_pixels <= 200:
        return jsonify({"error": "黑边处理像素必须在 0 到 200 之间"}), 400
    if filter_mode not in {"auto", "black-white", "color"}:
        return jsonify({"error": "校正模式必须是 auto、black-white 或 color"}), 400

    def task():
        return _run_document_batch(source, output_dir, border_trim_pixels, filter_mode, "correct")

    return _sse_response(task)


@app.route("/api/scan-document", methods=["POST"])
def run_document_scan():
    data = request.get_json() or {}
    input_path = data.get("input_path", "").strip()
    output_dir = data.get("output_dir", "").strip()
    filter_mode = data.get("filter_mode", "auto").strip().lower()
    try:
        border_trim_pixels = int(data.get("border_trim_pixels", 20))
    except (TypeError, ValueError):
        return jsonify({"error": "黑边处理像素必须是整数"}), 400
    if not input_path or not output_dir:
        return jsonify({"error": "请填写待扫描图片/目录和输出目录"}), 400
    source = Path(os.path.abspath(os.path.expanduser(input_path)))
    output_dir = os.path.abspath(os.path.expanduser(output_dir))
    if not source.is_file() and not source.is_dir():
        return jsonify({"error": f"输入图片或目录不存在: {source}"}), 400
    if os.path.exists(output_dir) and not os.path.isdir(output_dir):
        return jsonify({"error": f"输出路径不是目录: {output_dir}"}), 400
    if not 0 <= border_trim_pixels <= 200:
        return jsonify({"error": "黑边处理像素必须在 0 到 200 之间"}), 400
    if filter_mode not in {"auto", "black-white", "color"}:
        return jsonify({"error": "校正模式必须是 auto、black-white 或 color"}), 400

    def task():
        return _run_document_batch(source, output_dir, border_trim_pixels, filter_mode, "scan")

    return _sse_response(task)


@app.route("/api/repair-document-borders", methods=["POST"])
def run_document_border_repair():
    data = request.get_json() or {}
    input_path = data.get("input_path", "").strip()
    output_dir = data.get("output_dir", "").strip()
    try:
        border_trim_pixels = int(data.get("border_trim_pixels", 20))
    except (TypeError, ValueError):
        return jsonify({"error": "黑边处理像素必须是整数"}), 400
    if not input_path or not output_dir:
        return jsonify({"error": "请填写待修复图片/目录和输出目录"}), 400
    source = Path(os.path.abspath(os.path.expanduser(input_path)))
    output_dir = os.path.abspath(os.path.expanduser(output_dir))
    if not source.is_file() and not source.is_dir():
        return jsonify({"error": f"输入图片或目录不存在: {source}"}), 400
    if os.path.exists(output_dir) and not os.path.isdir(output_dir):
        return jsonify({"error": f"输出路径不是目录: {output_dir}"}), 400
    if not 0 <= border_trim_pixels <= 200:
        return jsonify({"error": "黑边处理像素必须在 0 到 200 之间"}), 400

    def task():
        return _run_document_batch(source, output_dir, border_trim_pixels, "auto", "repair")

    return _sse_response(task)


@app.route("/api/manual-correct-document", methods=["POST"])
def run_manual_document_correction():
    data = request.get_json() or {}
    input_path = data.get("input_path", "").strip()
    output_dir = data.get("output_dir", "").strip()
    corners = data.get("corners")
    filter_mode = data.get("filter_mode", "auto").strip().lower()
    try:
        border_trim_pixels = int(data.get("border_trim_pixels", 20))
        corners = [[float(point[0]), float(point[1])] for point in corners]
    except (TypeError, ValueError, IndexError):
        return jsonify({"error": "请提供四个有效的文档角点坐标"}), 400
    if not input_path or not output_dir:
        return jsonify({"error": "请填写单张图片和输出目录"}), 400
    source = Path(os.path.abspath(os.path.expanduser(input_path)))
    output_dir = os.path.abspath(os.path.expanduser(output_dir))
    if not source.is_file():
        return jsonify({"error": "手动校正必须输入单张图片"}), 400
    if len(corners) != 4:
        return jsonify({"error": "必须选择文档四个角点"}), 400
    if os.path.exists(output_dir) and not os.path.isdir(output_dir):
        return jsonify({"error": f"输出路径不是目录: {output_dir}"}), 400
    if not 0 <= border_trim_pixels <= 200:
        return jsonify({"error": "黑边处理像素必须在 0 到 200 之间"}), 400
    if filter_mode not in {"auto", "black-white", "color"}:
        return jsonify({"error": "校正模式必须是 auto、black-white 或 color"}), 400

    def task():
        from documentScanner import manual_correct_document, output_path_for_document
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        destination = output_path_for_document(source, output_dir, suffix="_manual")
        result = manual_correct_document(
            source,
            destination,
            corners,
            border_trim_pixels=border_trim_pixels,
            filter_mode=filter_mode,
        )
        print(f"[完成] 手动校正: {source.name} -> {result.output_path}（{result.filter_mode}）", flush=True)
        return {"output_dir": output_dir, "output_path": str(result.output_path)}

    return _sse_response(task)


@app.route("/api/rename-document", methods=["POST"])
def rename_document():
    data = request.get_json() or {}
    input_path = data.get("input_path", "").strip()

    if not input_path:
        return jsonify({"error": "请填写要识别并重命名的图片、PDF 或目录路径"}), 400

    input_path = os.path.abspath(os.path.expanduser(input_path))
    if not os.path.isfile(input_path) and not os.path.isdir(input_path):
        return jsonify({"error": f"待重命名文档或目录不存在: {input_path}"}), 400

    def task():
        logger.info("开始识别并重命名文档: %s", input_path)
        if os.path.isfile(input_path):
            source_path = Path(input_path)
            if _has_medical_record_filename(source_path):
                print(f"[跳过] 文件名已符合就诊日期_医院_科室规范: {source_path.name}")
                return {"output_path": str(source_path), "skipped_already_named_count": 1}
            output_path, metadata = _rename_medical_record_file(input_path)
            number_label = (
                "就诊卡号" if metadata.document_type == "prescription"
                else "ID号" if metadata.hospital == "友谊医院"
                else "门诊号"
            )
            date_labels = {
                "examination-request": "打印日期",
                "laboratory-request": "打印日期",
                "laboratory-report": "报告日期",
                "examination-report": "收到日期",
            }
            date_label = date_labels.get(metadata.document_type, "就诊日期")
            department_label = "送检科室" if metadata.document_type == "examination-report" else ("科别" if metadata.document_type.endswith("-request") or metadata.document_type.endswith("-report") else "就诊科室")
            print(f"[信息] {department_label}: {metadata.department}")
            print(f"[信息] {number_label}: {metadata.outpatient_number}")
            print(f"[信息] {date_label}: {metadata.visit_date}")
            print(f"[信息] 就诊医院: {metadata.hospital}")
            if metadata.test_type:
                print(f"[信息] 检验类型: {metadata.test_type}")
            print(f"[完成] 已重命名文档: {output_path}")
            return {"output_path": str(output_path)}

        all_files = sorted(path for path in Path(input_path).rglob("*") if path.is_file())
        all_pdf_files = [path for path in all_files if path.suffix.lower() == ".pdf"]
        already_named_files = [path for path in all_pdf_files if _has_medical_record_filename(path)]
        pdf_files = [path for path in all_pdf_files if not _has_medical_record_filename(path)]
        skipped_non_pdf_count = len(all_files) - len(all_pdf_files)
        skipped_already_named_count = len(already_named_files)
        if skipped_non_pdf_count:
            print(f"[跳过] 非 PDF 文件 {skipped_non_pdf_count} 个")
        if skipped_already_named_count:
            print(f"[跳过] 已符合命名规范的 PDF 文件 {skipped_already_named_count} 个")
        if not pdf_files:
            print("[完成] 没有需要识别并重命名的 PDF 文件")
            return {
                "processed_count": 0,
                "failed_count": 0,
                "skipped_non_pdf_count": skipped_non_pdf_count,
                "skipped_already_named_count": skipped_already_named_count,
                "output_paths": [],
            }

        successful_paths = []
        failed_count = 0
        print(f"[信息] 共找到 {len(pdf_files)} 个 PDF，开始批量识别并重命名")
        recognition_results = _recognize_visit_metadata_batch_in_paddle(pdf_files)
        for index, pdf_path in enumerate(pdf_files, start=1):
            print(f"\n[处理 {index}/{len(pdf_files)}] {pdf_path}")
            try:
                metadata = recognition_results.get(pdf_path)
                if isinstance(metadata, Exception):
                    raise metadata
                if metadata is None:
                    raise RuntimeError("文字识别组件未返回此文件的结果")
                test_type = getattr(metadata, "test_type", "")
                if test_type:
                    print(f"[信息] 检验类型: {test_type}")
                output_path = _rename_medical_record_file_with_metadata(pdf_path, metadata)
                successful_paths.append(str(output_path))
                print(f"[完成] 重命名: {pdf_path.name} -> {output_path.name}")
            except Exception as exc:
                failed_count += 1
                print(f"[跳过] 未识别到完整医疗文档信息或 OCR 失败: {exc}")

        print(
            "\n[完成] "
            f"成功重命名 {len(successful_paths)} 个 PDF，"
            f"跳过 {failed_count} 个 PDF、{skipped_already_named_count} 个已命名 PDF、{skipped_non_pdf_count} 个非 PDF 文件"
        )
        return {
            "processed_count": len(successful_paths),
            "failed_count": failed_count,
            "skipped_non_pdf_count": skipped_non_pdf_count,
            "skipped_already_named_count": skipped_already_named_count,
            "output_paths": successful_paths,
        }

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
