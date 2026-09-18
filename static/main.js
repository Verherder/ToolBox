/* ==========================================================================
   ToolBox frontend logic
   ========================================================================== */

const ToolBoxUI = (() => {
  const LOG_PLACEHOLDER = '<span class="log-placeholder">日志将在此显示...</span>';

  function $(id) {
    return document.getElementById(id);
  }

  function value(id) {
    return ($(id)?.value || "").trim();
  }

  function setValue(id, nextValue) {
    const element = $(id);
    if (element) {
      element.value = nextValue;
      element.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }

  function clearLog(logId) {
    const logEl = $(logId);
    if (logEl) {
      logEl.innerHTML = LOG_PLACEHOLDER;
    }
  }

  function appendLog(logEl, text) {
    logEl.textContent += text;
    logEl.scrollTop = logEl.scrollHeight;
  }

  function setButtonLoading(btn, isLoading, loadingText = " 运行中...") {
    if (!btn) {
      return;
    }

    if (isLoading) {
      btn.dataset.originalText = btn.textContent;
      btn.disabled = true;
      btn.textContent = loadingText;
      btn.classList.add("spinning");
      return;
    }

    btn.disabled = false;
    btn.textContent = btn.dataset.originalText || btn.textContent;
    btn.classList.remove("spinning");
    delete btn.dataset.originalText;
  }

  async function getJson(url, options = {}) {
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.error || response.statusText);
    }
    return data;
  }

  function buildBrowseUrl({ mode, prompt = "", defaultName = "", fileTypes = "" }) {
    const params = new URLSearchParams({ mode, prompt });
    if (defaultName) {
      params.set("default", defaultName);
    }
    if (fileTypes) {
      params.set("types", fileTypes);
    }
    return `/api/browse?${params.toString()}`;
  }

  async function browsePath({ targetId, mode, prompt, defaultName, fileTypes }) {
    const data = await getJson(buildBrowseUrl({ mode, prompt, defaultName, fileTypes }));
    if (data.path) {
      setValue(targetId, data.path);
    }
    return data.path || "";
  }

  async function openDirectory(path) {
    return getJson("/api/open-dir", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
  }

  async function revealPath(path) {
    return getJson("/api/reveal-path", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
  }

  function bindPathFields() {
    document.querySelectorAll(".path-field").forEach((field) => {
      const targetId = field.dataset.target;
      const browseBtn = field.querySelector(".btn-path-browse");
      const dirPickerBtn = field.querySelector(".btn-path-dir");
      const openBtn = field.querySelector(".btn-path-open");
      const revealBtn = field.querySelector(".btn-path-reveal");

      browseBtn?.addEventListener("click", async () => {
        setButtonLoading(browseBtn, true, "浏览...");
        try {
          await browsePath({
            targetId,
            mode: field.dataset.picker || "dir",
            prompt: field.dataset.prompt || "",
            defaultName: field.dataset.default || "",
            fileTypes: field.dataset.types || "",
          });
        } catch (err) {
          alert(`选择路径失败: ${err.message || err}`);
        } finally {
          setButtonLoading(browseBtn, false);
        }
      });

      dirPickerBtn?.addEventListener("click", async () => {
        setButtonLoading(dirPickerBtn, true, "选择...");
        try {
          await browsePath({
            targetId,
            mode: "dir",
            prompt: "选择目录",
          });
        } catch (err) {
          alert(`选择目录失败: ${err.message || err}`);
        } finally {
          setButtonLoading(dirPickerBtn, false);
        }
      });

      openBtn?.addEventListener("click", async () => {
        const path = value(targetId);
        if (!path) {
          alert("请先填写目录路径。");
          return;
        }

        setButtonLoading(openBtn, true, "打开...");
        try {
          await openDirectory(path);
        } catch (err) {
          alert(`打开目录失败: ${err.message || err}`);
        } finally {
          setButtonLoading(openBtn, false);
        }
      });

      revealBtn?.addEventListener("click", async () => {
        const path = value(targetId);
        if (!path) {
          alert("请先填写路径。");
          return;
        }

        setButtonLoading(revealBtn, true, "打开...");
        try {
          await revealPath(path);
        } catch (err) {
          alert(`定位路径失败: ${err.message || err}`);
        } finally {
          setButtonLoading(revealBtn, false);
        }
      });
    });
  }

  function requireValues(fields, message) {
    const payload = {};
    for (const field of fields) {
      const nextValue = value(field.id);
      if (!nextValue) {
        alert(message);
        return null;
      }
      payload[field.name || field.id] = nextValue;
    }
    return payload;
  }

  function bindInputCache(entries) {
    entries.forEach(({ id, key }) => {
      const element = $(id);
      if (!element) {
        return;
      }

      const cached = localStorage.getItem(key);
      if (cached) {
        element.value = cached;
      }

      element.addEventListener("change", () => {
        localStorage.setItem(key, value(id));
      });
    });
  }

  function saveInputCache(entries) {
    entries.forEach(({ id, key }) => {
      localStorage.setItem(key, value(id));
    });
  }

  function runTask({ endpoint, payload, btn, logId, onDone, onProgress }) {
    const logEl = $(logId);
    if (!logEl) {
      return;
    }

    logEl.textContent = "";
    setButtonLoading(btn, true);

    fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }).then((response) => {
      if (!response.ok) {
        return response.text().then((body) => {
          let message = response.statusText || `HTTP ${response.status}`;
          try {
            const data = JSON.parse(body);
            message = data.error || message;
          } catch (_) {
            if (body.trimStart().startsWith("<")) {
              message = `${message}（服务返回 HTML 页面，请重启 ToolBox 服务后重试）`;
            }
          }
          appendLog(logEl, `[请求失败] ${message}\n`);
          setButtonLoading(btn, false);
        });
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      function pump() {
        reader.read().then(({ done, value: chunk }) => {
          if (done) {
            setButtonLoading(btn, false);
            return;
          }

          buffer += decoder.decode(chunk, { stream: true });
          const parts = buffer.split("\n\n");
          buffer = parts.pop();

          parts.forEach((part) => {
            const line = part.trim();
            if (!line.startsWith("data:")) {
              return;
            }

            try {
              const msg = JSON.parse(line.slice(5).trim());
              if (msg.output) {
                appendLog(logEl, msg.output);
                const progress = msg.output.match(/\[进度\]\s*(\d+)\s*\/\s*(\d+)/);
                if (progress) {
                  onProgress?.({ current: Number(progress[1]), total: Number(progress[2]) });
                }
              }
              if (msg.done) {
                setButtonLoading(btn, false);
                onDone?.(msg);
              }
            } catch (_) {}
          });

          pump();
        }).catch((err) => {
          appendLog(logEl, `\n[连接错误] ${err}\n`);
          setButtonLoading(btn, false);
        });
      }

      pump();
    }).catch((err) => {
      appendLog(logEl, `\n[请求错误] ${err}\n`);
      setButtonLoading(btn, false);
    });
  }

  return {
    $,
    value,
    setValue,
    clearLog,
    appendLog,
    setButtonLoading,
    browsePath,
    openDirectory,
    revealPath,
    getJson,
    escapeHtml: (text) => String(text).replace(/[&<>"']/g, (char) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char])),
    bindPathFields,
    requireValues,
    bindInputCache,
    saveInputCache,
    runTask,
  };
})();

// Sidebar navigation
document.querySelectorAll(".nav-item").forEach((item) => {
  item.addEventListener("click", (event) => {
    event.preventDefault();
    const target = item.dataset.panel;

    document.querySelectorAll(".nav-item").forEach((navItem) => navItem.classList.remove("active"));
    item.classList.add("active");

    document.querySelectorAll(".panel").forEach((panel) => panel.classList.remove("active"));
    ToolBoxUI.$(`panel-${target}`).classList.add("active");
  });
});

ToolBoxUI.bindPathFields();

function closeMedicalConfigModal() {
  ToolBoxUI.$("medical-config-modal").hidden = true;
}

function appendMedicalConfigRow(number = "", hospital = "") {
  const rows = ToolBoxUI.$("medical-config-rows");
  const row = document.createElement("div");
  row.className = "medical-config-row";
  row.innerHTML = `<input class="medical-config-number" value="${ToolBoxUI.escapeHtml(number)}" placeholder="门诊号/就诊卡号"><input class="medical-config-hospital" value="${ToolBoxUI.escapeHtml(hospital)}" placeholder="医院名称"><button class="btn-remove-config" type="button">删除</button>`;
  row.querySelector(".btn-remove-config").addEventListener("click", () => row.remove());
  rows.appendChild(row);
}

function renderMedicalConfigRows(mappings) {
  const rows = ToolBoxUI.$("medical-config-rows");
  rows.innerHTML = "";
  Object.entries(mappings).forEach(([number, hospital]) => {
    appendMedicalConfigRow(number, hospital);
  });
}

async function loadMedicalConfig() {
  const data = await ToolBoxUI.getJson("/api/medical-config");
  renderMedicalConfigRows(data.outpatient_hospitals || {});
}

ToolBoxUI.$("btn-medical-config").addEventListener("click", async () => {
  const modal = ToolBoxUI.$("medical-config-modal");
  const status = ToolBoxUI.$("medical-config-status");
  modal.hidden = false;
  status.textContent = "读取中…";
  try {
    await loadMedicalConfig();
    status.textContent = "";
  } catch (error) {
    status.textContent = error.message || "读取失败";
  }
});

ToolBoxUI.$("btn-medical-config-add").addEventListener("click", () => {
  appendMedicalConfigRow();
  ToolBoxUI.$("medical-config-rows").lastElementChild.querySelector(".medical-config-number").focus();
});

ToolBoxUI.$("btn-medical-config-save").addEventListener("click", async () => {
  const status = ToolBoxUI.$("medical-config-status");
  const mappings = {};
  let invalid = false;
  document.querySelectorAll(".medical-config-row").forEach((row) => {
    const number = row.querySelector(".medical-config-number").value.trim();
    const hospital = row.querySelector(".medical-config-hospital").value.trim();
    if (!number || !hospital || mappings[number]) {
      invalid = true;
      return;
    }
    mappings[number] = hospital;
  });
  if (invalid) {
    status.textContent = "请填写完整且不重复的映射";
    return;
  }
  status.textContent = "保存中…";
  try {
    await ToolBoxUI.getJson("/api/medical-config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ outpatient_hospitals: mappings }),
    });
    status.textContent = "已保存";
  } catch (error) {
    status.textContent = error.message || "保存失败";
  }
});

document.querySelectorAll("[data-modal-close='medical-config-modal']").forEach((element) => {
  element.addEventListener("click", closeMedicalConfigModal);
});

// Clear log buttons.
document.querySelectorAll(".btn-clear-log").forEach((btn) => {
  btn.addEventListener("click", () => ToolBoxUI.clearLog(btn.dataset.log));
});

// PDF to PNG
function getMedicalInvoicePayload() {
  const payload = ToolBoxUI.requireValues([
    { id: "pdf2png-pdf-dir", name: "pdf_dir" },
    { id: "pdf2png-png-dir", name: "png_dir" },
    { id: "pdf2png-record-dir", name: "record_dir" },
  ], "请先填写 PDF 源目录、PNG 目标目录和病历目录。");

  if (!payload) {
    return null;
  }

  return payload;
}

const medicalStopButton = ToolBoxUI.$("btn-medical-stop");

function enableMedicalStop() {
  medicalStopButton.disabled = false;
}

function disableMedicalStop() {
  medicalStopButton.disabled = true;
}

medicalStopButton.addEventListener("click", async () => {
  medicalStopButton.disabled = true;
  try {
    const response = await fetch("/api/medical-insurance/stop", { method: "POST" });
    const result = await response.json();
    ToolBoxUI.appendLog(ToolBoxUI.$("log-pdf2png"), `\n[停止] ${result.message}\n`);
  } catch (error) {
    ToolBoxUI.appendLog(ToolBoxUI.$("log-pdf2png"), `\n[停止失败] ${error}\n`);
    medicalStopButton.disabled = false;
  }
});

ToolBoxUI.$("btn-pdf-rename").addEventListener("click", () => {
  const payload = getMedicalInvoicePayload();
  if (!payload) {
    return;
  }

  enableMedicalStop();
  ToolBoxUI.runTask({
    endpoint: "/api/medical-insurance",
    payload: { action: "rename", ...payload },
    btn: ToolBoxUI.$("btn-pdf-rename"),
    logId: "log-pdf2png",
    onDone: disableMedicalStop,
  });
});

ToolBoxUI.$("btn-pdf2png").addEventListener("click", () => {
  const payload = getMedicalInvoicePayload();
  if (!payload) {
    return;
  }

  enableMedicalStop();
  ToolBoxUI.runTask({
    endpoint: "/api/medical-insurance",
    payload: { action: "png", ...payload },
    btn: ToolBoxUI.$("btn-pdf2png"),
    logId: "log-pdf2png",
    onDone: disableMedicalStop,
  });
});

ToolBoxUI.$("btn-select-invoice-files").addEventListener("click", async () => {
  try {
    const result = await ToolBoxUI.getJson("/api/browse?mode=files&prompt=选择多个发票文件");
    if (result.paths?.length) {
      ToolBoxUI.$("invoice-sum-files").value = result.paths.join("\n");
    }
  } catch (error) {
    alert(`选择发票失败: ${error.message || error}`);
  }
});

ToolBoxUI.$("btn-sum-invoices").addEventListener("click", async () => {
  const paths = ToolBoxUI.$("invoice-sum-files").value.split(/\r?\n/).map((path) => path.trim()).filter(Boolean);
  if (!paths.length) {
    alert("请先选择或输入发票文件。");
    return;
  }
  const resultEl = ToolBoxUI.$("invoice-sum-result");
  resultEl.textContent = "计算中…";
  try {
    const result = await ToolBoxUI.getJson("/api/sum-medical-invoices", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ paths }),
    });
    resultEl.textContent = `有效 ${result.count} 个，发票金额：${result.total}，个人支付：${result.personal_total}`;
    const log = ToolBoxUI.$("log-pdf2png");
    ToolBoxUI.appendLog(log, `\n[金额合计] 有效 ${result.count} 个，发票金额：${result.total}，个人支付：${result.personal_total}\n`);
    result.skipped.forEach((item) => ToolBoxUI.appendLog(log, `[跳过] ${item.name || item.path}: ${item.reason}\n`));
  } catch (error) {
    resultEl.textContent = "计算失败";
    ToolBoxUI.appendLog(ToolBoxUI.$("log-pdf2png"), `\n[金额合计失败] ${error}\n`);
  }
});

// Clean filenames
ToolBoxUI.$("btn-clean-filenames").addEventListener("click", () => {
  const payload = ToolBoxUI.requireValues([
    { id: "clean-target-dir", name: "target_dir" },
  ], "请先填写目标目录。");

  if (!payload) {
    return;
  }

  ToolBoxUI.runTask({
    endpoint: "/api/clean-filenames",
    payload: { ...payload, chars: ToolBoxUI.$("clean-chars").value },
    btn: ToolBoxUI.$("btn-clean-filenames"),
    logId: "log-clean-filenames",
  });
});

// Decode QR code
ToolBoxUI.$("btn-decode-qr").addEventListener("click", () => {
  const payload = ToolBoxUI.requireValues([
    { id: "qr-input-dir", name: "input_dir" },
    { id: "qr-output-file", name: "output_file" },
  ], "请先填写图片目录和输出文件路径。");

  if (!payload) {
    return;
  }

  ToolBoxUI.runTask({
    endpoint: "/api/decode-qr",
    payload,
    btn: ToolBoxUI.$("btn-decode-qr"),
    logId: "log-decode-qr",
  });
});

// Text recognition
const textRecognitionCacheEntries = [
  { id: "ocr-input", key: "toolbox.ocr.input" },
  { id: "ocr-output", key: "toolbox.ocr.output" },
];

ToolBoxUI.bindInputCache(textRecognitionCacheEntries);

ToolBoxUI.$("btn-recognize-text").addEventListener("click", () => {
  const payload = ToolBoxUI.requireValues([
    { id: "ocr-input", name: "input_path" },
    { id: "ocr-output", name: "output_path" },
  ], "请先填写待识别图片和结果文本路径。");

  if (!payload) {
    return;
  }

  if (!/\.txt$/i.test(payload.output_path)) {
    alert("识别结果必须保存为 .txt 文件。");
    return;
  }

  ToolBoxUI.saveInputCache(textRecognitionCacheEntries);
  ToolBoxUI.runTask({
    endpoint: "/api/recognize-text",
    payload: { ...payload, profile: ToolBoxUI.$("ocr-profile").value },
    btn: ToolBoxUI.$("btn-recognize-text"),
    logId: "log-text-recognition",
  });
});

// Medical document recognition and rename
const medicalRenameCacheEntries = [
  { id: "document-rename-input", key: "toolbox.document-scanner.rename-input" },
  { id: "document-rename-dir", key: "toolbox.document-scanner.rename-dir" },
];

ToolBoxUI.bindInputCache(medicalRenameCacheEntries);

// Document scanner
const documentScannerCacheEntries = [
  { id: "document-input", key: "toolbox.document-scanner.input" },
  { id: "document-output", key: "toolbox.document-scanner.output" },
  { id: "document-border-trim", key: "toolbox.document-scanner.border-trim" },
];

ToolBoxUI.bindInputCache(documentScannerCacheEntries);

function getDocumentScannerPayload() {
  const payload = ToolBoxUI.requireValues([
    { id: "document-input", name: "input_path" },
    { id: "document-output", name: "output_dir" },
  ], "请先填写文档图片/目录和输出目录。");

  if (!payload) {
    return;
  }

  const borderTrimPixels = Number.parseInt(ToolBoxUI.value("document-border-trim"), 10);
  if (!Number.isInteger(borderTrimPixels) || borderTrimPixels < 0 || borderTrimPixels > 200) {
    alert("黑边处理像素必须是 0 到 200 之间的整数。");
    return;
  }
  payload.border_trim_pixels = borderTrimPixels;
  payload.filter_mode = ToolBoxUI.$("document-filter-mode").value;
  return payload;
}

function runDocumentScanner(endpoint, button) {
  const payload = getDocumentScannerPayload();
  if (!payload) {
    return;
  }

  ToolBoxUI.saveInputCache(documentScannerCacheEntries);

  ToolBoxUI.runTask({
    endpoint,
    payload,
    btn: button,
    logId: "log-document-scanner",
    onDone: (message) => {
      if (message.result?.output_dir) {
        ToolBoxUI.setValue("document-output", message.result.output_dir);
      }
    },
  });
}

ToolBoxUI.$("btn-extract-document").addEventListener("click", () => {
  runDocumentScanner("/api/extract-document", ToolBoxUI.$("btn-extract-document"));
});

ToolBoxUI.$("btn-correct-document").addEventListener("click", () => {
  runDocumentScanner("/api/correct-document", ToolBoxUI.$("btn-correct-document"));
});

ToolBoxUI.$("btn-scan-document").addEventListener("click", () => {
  runDocumentScanner("/api/scan-document", ToolBoxUI.$("btn-scan-document"));
});

ToolBoxUI.$("btn-repair-document").addEventListener("click", () => {
  runDocumentScanner("/api/repair-document-borders", ToolBoxUI.$("btn-repair-document"));
});

const manualCorrectionButton = ToolBoxUI.$("btn-manual-correct-document");
const manualCorrectionPanel = ToolBoxUI.$("manual-correction-panel");
const manualCorrectionCanvas = ToolBoxUI.$("manual-correction-canvas");
const manualResetButton = ToolBoxUI.$("btn-manual-reset");
let manualCorrectionImage = null;
let manualCorrectionPoints = [];

function drawManualCorrectionCanvas() {
  if (!manualCorrectionImage) return;
  const context = manualCorrectionCanvas.getContext("2d");
  context.clearRect(0, 0, manualCorrectionCanvas.width, manualCorrectionCanvas.height);
  context.drawImage(manualCorrectionImage, 0, 0, manualCorrectionCanvas.width, manualCorrectionCanvas.height);
  context.strokeStyle = "#ff3b30";
  context.lineWidth = 3;
  context.fillStyle = "#ff3b30";
  manualCorrectionPoints.forEach((point, index) => {
    context.beginPath();
    context.arc(point.x, point.y, 7, 0, Math.PI * 2);
    context.fill();
    context.fillStyle = "#ffffff";
    context.font = "bold 16px sans-serif";
    context.fillText(String(index + 1), point.x + 9, point.y - 9);
    context.fillStyle = "#ff3b30";
  });
  if (manualCorrectionPoints.length > 1) {
    context.beginPath();
    manualCorrectionPoints.forEach((point, index) => index ? context.lineTo(point.x, point.y) : context.moveTo(point.x, point.y));
    context.stroke();
  }
  if (manualCorrectionPoints.length === 4) {
    context.lineTo(manualCorrectionPoints[0].x, manualCorrectionPoints[0].y);
    context.stroke();
  }
}

function resetManualCorrection() {
  manualCorrectionPoints = [];
  drawManualCorrectionCanvas();
}

manualResetButton.addEventListener("click", resetManualCorrection);
manualCorrectionCanvas.addEventListener("click", (event) => {
  if (!manualCorrectionImage || manualCorrectionPoints.length >= 4) return;
  const bounds = manualCorrectionCanvas.getBoundingClientRect();
  manualCorrectionPoints.push({ x: event.clientX - bounds.left, y: event.clientY - bounds.top });
  drawManualCorrectionCanvas();
});

manualCorrectionButton.addEventListener("click", async () => {
  if (manualCorrectionImage) {
    if (manualCorrectionPoints.length !== 4) {
      alert("请先点击文档四个角点。");
      return;
    }
    const payload = getDocumentScannerPayload();
    if (!payload) return;
    const scaleX = manualCorrectionImage.naturalWidth / manualCorrectionCanvas.width;
    const scaleY = manualCorrectionImage.naturalHeight / manualCorrectionCanvas.height;
    payload.corners = manualCorrectionPoints.map((point) => [point.x * scaleX, point.y * scaleY]);
    ToolBoxUI.runTask({
      endpoint: "/api/manual-correct-document",
      payload,
      btn: manualCorrectionButton,
      logId: "log-document-scanner",
      onDone: () => {
        manualCorrectionButton.textContent = "⌖ 手动校正";
        manualCorrectionPanel.hidden = true;
        manualCorrectionImage = null;
        resetManualCorrection();
      },
    });
    return;
  }

  const inputPath = ToolBoxUI.value("document-input");
  if (!inputPath) {
    alert("手动校正请先选择单张图片。");
    return;
  }
  try {
    const response = await fetch(`/api/document-preview?path=${encodeURIComponent(inputPath)}`);
    if (!response.ok) throw new Error("无法读取预览图片");
    manualCorrectionImage = new Image();
    manualCorrectionImage.onload = () => {
      const maxWidth = Math.min(1000, manualCorrectionImage.naturalWidth);
      const scale = maxWidth / manualCorrectionImage.naturalWidth;
      manualCorrectionCanvas.width = Math.round(manualCorrectionImage.naturalWidth * scale);
      manualCorrectionCanvas.height = Math.round(manualCorrectionImage.naturalHeight * scale);
      manualCorrectionPanel.hidden = false;
      manualCorrectionButton.textContent = "确定";
      resetManualCorrection();
    };
    manualCorrectionImage.src = URL.createObjectURL(await response.blob());
  } catch (error) {
    manualCorrectionImage = null;
    alert(`加载图片失败: ${error.message || error}`);
  }
});

ToolBoxUI.$("btn-rename-document").addEventListener("click", () => {
  const inputPath = ToolBoxUI.value("document-rename-input");
  const directoryPath = ToolBoxUI.value("document-rename-dir");
  if (!inputPath && !directoryPath) {
    alert("请先选择要识别并重命名的图片/PDF 文档，或批量处理目录。");
    return;
  }
  if (inputPath && directoryPath) {
    alert("请只填写单个文档或批量处理目录其中一项。");
    return;
  }

  ToolBoxUI.saveInputCache(medicalRenameCacheEntries);
  const progressEl = ToolBoxUI.$("document-rename-progress");
  const progressLabel = ToolBoxUI.$("document-rename-progress-label");
  const progressBar = ToolBoxUI.$("document-rename-progress-bar");
  progressEl.hidden = false;
  progressLabel.textContent = "准备识别…";
  progressBar.style.width = "0%";

  ToolBoxUI.runTask({
    endpoint: "/api/rename-document",
    payload: { input_path: inputPath || directoryPath },
    btn: ToolBoxUI.$("btn-rename-document"),
    logId: "log-document-rename",
    onProgress: ({ current, total }) => {
      const percentage = total ? (current / total) * 100 : 0;
      progressLabel.textContent = `识别进度：${current} / ${total}`;
      progressBar.style.width = `${percentage}%`;
    },
    onDone: (message) => {
      const outputPath = message.result?.output_path;
      if (outputPath && inputPath) {
        ToolBoxUI.setValue("document-rename-input", outputPath);
      }
      if (message.result?.processed_count !== undefined) {
        progressLabel.textContent = "批量处理完成";
        progressBar.style.width = "100%";
      }
    },
  });
});

// PPT migration
const migrateCacheEntries = [
  { id: "migrate-source", key: "toolbox.migrate.source" },
  { id: "migrate-template", key: "toolbox.migrate.template" },
  { id: "migrate-output", key: "toolbox.migrate.output" },
];

ToolBoxUI.bindInputCache(migrateCacheEntries);

ToolBoxUI.$("btn-migrate-ppt").addEventListener("click", () => {
  const payload = ToolBoxUI.requireValues([
    { id: "migrate-source", name: "source_path" },
    { id: "migrate-template", name: "template_path" },
    { id: "migrate-output", name: "output_path" },
  ], "请先填写源PPT、模板PPT和输出路径。");

  if (!payload) {
    return;
  }

  if (!payload.source_path.toLowerCase().endsWith(".pptx")
      || !payload.template_path.toLowerCase().endsWith(".pptx")
      || !payload.output_path.toLowerCase().endsWith(".pptx")) {
    alert("源PPT、模板PPT和输出路径都必须是 .pptx。");
    return;
  }

  ToolBoxUI.saveInputCache(migrateCacheEntries);

  ToolBoxUI.runTask({
    endpoint: "/api/migrate-ppt",
    payload,
    btn: ToolBoxUI.$("btn-migrate-ppt"),
    logId: "log-migrate-ppt",
  });
});

// Sync files
const syncCacheEntries = [
  { id: "sync-dir1", key: "toolbox.sync.dir1" },
  { id: "sync-dir2", key: "toolbox.sync.dir2" },
];

ToolBoxUI.bindInputCache(syncCacheEntries);

const openSyncBackupBtn = ToolBoxUI.$("btn-open-sync-backup");
let latestSyncBackupDir = "";

openSyncBackupBtn.addEventListener("click", async () => {
  if (!latestSyncBackupDir) {
    return;
  }

  ToolBoxUI.setButtonLoading(openSyncBackupBtn, true, "打开...");
  try {
    await ToolBoxUI.openDirectory(latestSyncBackupDir);
  } catch (err) {
    alert(`打开备份目录失败: ${err.message || err}`);
  } finally {
    ToolBoxUI.setButtonLoading(openSyncBackupBtn, false);
  }
});

ToolBoxUI.$("btn-sync-files").addEventListener("click", () => {
  const payload = ToolBoxUI.requireValues([
    { id: "sync-dir1", name: "dir1" },
    { id: "sync-dir2", name: "dir2" },
  ], "请先填写两个目录路径。");

  if (!payload) {
    return;
  }

  ToolBoxUI.saveInputCache(syncCacheEntries);

  if (!confirm(`即将把目录 2 中多余的文件移至备份目录：\n\n目录 1（参考）：${payload.dir1}\n目录 2（清理）：${payload.dir2}\n\n确定继续？`)) {
    return;
  }

  latestSyncBackupDir = "";
  openSyncBackupBtn.disabled = true;

  ToolBoxUI.runTask({
    endpoint: "/api/sync-files",
    payload,
    btn: ToolBoxUI.$("btn-sync-files"),
    logId: "log-sync-files",
    onDone: (message) => {
      if (message.error) {
        return;
      }
      latestSyncBackupDir = message.result?.backup_dir || "";
      openSyncBackupBtn.disabled = !latestSyncBackupDir;
      if (!latestSyncBackupDir) {
        ToolBoxUI.appendLog(
          ToolBoxUI.$("log-sync-files"),
          "\n本次没有生成备份目录。\n",
        );
      }
    },
  });
});
