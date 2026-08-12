const form = document.getElementById("upload-form");
const fileInput = document.getElementById("file-input");
const dropzone = document.getElementById("dropzone");
const fileName = document.getElementById("file-name");
const submitBtn = document.getElementById("submit-btn");
const statusEl = document.getElementById("status");
const progress = document.getElementById("progress");

function setStatus(text, type = "") {
  statusEl.hidden = !text;
  statusEl.textContent = text;
  statusEl.className = `status ${type}`.trim();
}

function setBusy(busy) {
  submitBtn.disabled = busy;
  fileInput.disabled = busy;
  progress.hidden = !busy;
}

fileInput.addEventListener("change", () => {
  const file = fileInput.files?.[0];
  fileName.textContent = file ? file.name : "";
});

["dragenter", "dragover"].forEach((eventName) => {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.add("dragover");
  });
});

["dragleave", "drop"].forEach((eventName) => {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
  });
});

dropzone.addEventListener("drop", (event) => {
  const file = event.dataTransfer?.files?.[0];
  if (!file) return;
  const transfer = new DataTransfer();
  transfer.items.add(file);
  fileInput.files = transfer.files;
  fileName.textContent = file.name;
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = fileInput.files?.[0];
  if (!file) {
    setStatus("Выберите файл для загрузки.", "error");
    return;
  }

  const body = new FormData();
  body.append("file", file);

  setBusy(true);
  setStatus("Файл загружен. Идёт транскрибация через Yandex SpeechKit и аудит РОПа… Это может занять несколько минут.");

  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      body,
    });
    const payload = await response.json().catch(() => ({}));

    if (!response.ok) {
      const detail = payload.detail || "Ошибка обработки файла.";
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }

    setStatus("Готово. Открываю результат…", "ok");
    window.location.href = payload.redirect_url || `/audits/${payload.id}`;
  } catch (error) {
    setStatus(error.message || "Не удалось обработать файл.", "error");
    setBusy(false);
  }
});
