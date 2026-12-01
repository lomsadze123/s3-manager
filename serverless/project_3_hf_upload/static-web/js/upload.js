// Lecture 8: read the chosen image, send it with the chosen model to the API, show the answer.
// window.UPLOAD_API_URL, window.MODELS and window.MAX_IMAGE_BYTES are written into the page
// by show_form in handler.py (or by js/config.js when the page is opened from disk).

(function () {
  const ALLOWED_TYPES = ["image/jpeg", "image/png", "image/gif", "image/webp"];
  const maxBytes = window.MAX_IMAGE_BYTES || 4 * 1024 * 1024;

  const form = document.getElementById("uploadForm");
  const fileInput = document.getElementById("image");
  const modelSelect = document.getElementById("model");
  const dropzone = document.getElementById("dropzone");
  const dropzoneText = document.getElementById("dropzoneText");
  const preview = document.getElementById("preview");
  const submitButton = document.getElementById("submitButton");
  const spinner = submitButton.querySelector(".spinner");
  const buttonText = submitButton.querySelector(".button-text");
  const message = document.getElementById("message");
  const resultSection = document.getElementById("result");

  // Fill the model dropdown from the list the Lambda sent.
  Object.entries(window.MODELS || {}).forEach(([id, label]) => {
    const option = document.createElement("option");
    option.value = id;
    option.textContent = `${label} — ${id}`;
    modelSelect.appendChild(option);
  });

  function showMessage(text, kind) {
    message.textContent = text;
    message.className = `message ${kind}`;
    message.hidden = false;
  }

  function setLoading(loading) {
    submitButton.disabled = loading;
    spinner.hidden = !loading;
    buttonText.textContent = loading ? "Analysing the image…" : "Submit";
  }

  // Returns an error text, or "" when the file is fine.
  function checkFile(file) {
    if (!file) return "Choose an image first.";
    if (!ALLOWED_TYPES.includes(file.type)) return "Only JPEG, PNG, GIF and WEBP images are allowed.";
    if (file.size > maxBytes) {
      return `The image is ${(file.size / 1024 / 1024).toFixed(1)} MB; the limit is ${maxBytes / 1024 / 1024} MB.`;
    }
    return "";
  }

  function readAsBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      // result looks like "data:image/png;base64,iVBOR..."; keep only the part after the comma
      reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    });
  }

  fileInput.addEventListener("change", () => {
    const file = fileInput.files[0];
    message.hidden = true;
    if (!file) return;
    const error = checkFile(file);
    if (error) {
      showMessage(error, "error");
      preview.hidden = true;
      dropzoneText.hidden = false;
      return;
    }
    preview.src = URL.createObjectURL(file);
    preview.alt = file.name;
    preview.hidden = false;
    dropzoneText.hidden = true;
  });

  ["dragenter", "dragover"].forEach((name) =>
    dropzone.addEventListener(name, () => dropzone.classList.add("dragging"))
  );
  ["dragleave", "drop"].forEach((name) =>
    dropzone.addEventListener(name, () => dropzone.classList.remove("dragging"))
  );

  // Answers differ per model: a list of {label, score} (Hugging Face classification), the same
  // with a box (Hugging Face object detection), {label, confidence: "0.97", bounding_box}
  // (API Ninjas), [{generated_text}] (captioning) or {error}.
  function renderLabels(result) {
    const list = document.getElementById("labels");
    list.innerHTML = "";
    if (!Array.isArray(result)) return;

    result.forEach((entry) => {
      const li = document.createElement("li");
      if (entry && typeof entry.label === "string") {
        const percent = Math.round((Number(entry.score ?? entry.confidence) || 0) * 1000) / 10;
        const bar = document.createElement("span");
        bar.className = "bar";
        bar.style.width = `${percent}%`;
        const name = document.createElement("span");
        name.textContent = entry.label;
        const score = document.createElement("strong");
        score.textContent = `${percent}%`;
        li.append(bar, name, score);
      } else if (entry && typeof entry.generated_text === "string") {
        li.textContent = entry.generated_text;
      } else {
        return;
      }
      list.appendChild(li);
    });
  }

  function renderResult(data) {
    document.getElementById("resultId").textContent = data.id || "-";
    document.getElementById("resultKey").textContent = data.imageKey || "-";
    document.getElementById("resultModel").textContent = data.provider
      ? `${data.model} (${data.provider})`
      : data.model || "-";
    renderLabels(data.result);
    document.getElementById("rawJson").textContent = JSON.stringify(data.result, null, 2);
    resultSection.hidden = false;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    message.hidden = true;

    const file = fileInput.files[0];
    const error = checkFile(file);
    if (error) return showMessage(error, "error");
    if (!window.UPLOAD_API_URL) {
      return showMessage("No API URL. Open the page from the API Gateway URL printed by serverless deploy.", "error");
    }

    setLoading(true);
    try {
      const payload = {
        model: modelSelect.value,
        fileName: file.name,
        contentType: file.type,
        image: await readAsBase64(file),
      };
      const reply = await fetch(window.UPLOAD_API_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await reply.json().catch(() => ({}));

      if (reply.ok) {
        renderResult(data);
        showMessage("Done! Image saved to S3 and result saved to DynamoDB.", "ok");
      } else {
        if (data.id) renderResult(data); // the model failed, but the image and error were saved
        const details = (data.errors || []).join(" ") || (data.result && data.result.error) || "";
        showMessage(`${data.message || `Request failed (${reply.status})`}. ${details}`.trim(), "error");
      }
    } catch (err) {
      showMessage(`Could not reach the API: ${err.message}`, "error");
    } finally {
      setLoading(false);
    }
  });
})();
