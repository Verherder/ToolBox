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

  function runTask({ endpoint, payload, btn, logId, onDone }) {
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
        return response.json().then((data) => {
          appendLog(logEl, `[请求失败] ${data.error || response.statusText}\n`);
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
    clearLog,
    appendLog,
    setButtonLoading,
    browsePath,
    openDirectory,
    revealPath,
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

// Clear log buttons.
document.querySelectorAll(".btn-clear-log").forEach((btn) => {
  btn.addEventListener("click", () => ToolBoxUI.clearLog(btn.dataset.log));
});

// PDF to PNG
function getMedicalInvoicePayload() {
  const payload = ToolBoxUI.requireValues([
    { id: "pdf2png-pdf-dir", name: "pdf_dir" },
    { id: "pdf2png-png-dir", name: "png_dir" },
  ], "请先填写 PDF 源目录和 PNG 目标目录。");

  if (!payload) {
    return null;
  }

  payload.runtime_env = ToolBoxUI.$("pdf-runtime-env").value;
  return payload;
}

ToolBoxUI.$("btn-pdf-rename").addEventListener("click", () => {
  const payload = getMedicalInvoicePayload();
  if (!payload) {
    return;
  }

  ToolBoxUI.runTask({
    endpoint: "/api/medical-insurance",
    payload: { action: "rename", ...payload },
    btn: ToolBoxUI.$("btn-pdf-rename"),
    logId: "log-pdf2png",
  });
});

ToolBoxUI.$("btn-pdf2png").addEventListener("click", () => {
  const payload = getMedicalInvoicePayload();
  if (!payload) {
    return;
  }

  ToolBoxUI.runTask({
    endpoint: "/api/medical-insurance",
    payload: { action: "png", ...payload },
    btn: ToolBoxUI.$("btn-pdf2png"),
    logId: "log-pdf2png",
  });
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
