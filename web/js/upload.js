import { uploadDeck, runExtract } from "./api.js";
import { renderExtraction } from "./extraction.js";
import { loadDeck, renderThumbnails } from "./pdfviewer.js";

const MAX_BYTES = 30 * 1024 * 1024;
const HISTORY_KEY = "se_runs";

// ---- 이력 (localStorage) ----
export function loadHistory() {
  try {
    return JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
  } catch {
    return [];
  }
}

function saveHistory(list) {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(list));
  } catch {
    /* 저장 불가 환경(시크릿 모드 등)에서는 무시 */
  }
}

function setHistoryStatus(runId, status) {
  saveHistory(loadHistory().map((r) => (r.run_id === runId ? { ...r, status } : r)));
}

function addHistory(entry) {
  saveHistory([entry, ...loadHistory().filter((r) => r.run_id !== entry.run_id)]);
}

const STATUS_LABEL = { uploaded: "업로드됨", extracted: "추출 완료", evaluated: "평가 완료" };

export function renderHistory(el) {
  const list = loadHistory();
  if (!list.length) {
    el.className = "empty";
    el.textContent = "이력이 없습니다.";
    return;
  }
  el.className = "history";
  el.innerHTML = "";
  for (const r of list) {
    const a = document.createElement("a");
    a.className = "history-row";
    a.href = `/report/${r.run_id}`;
    const name = document.createElement("strong");
    name.textContent = r.company_name || r.filename || r.run_id;
    const when = document.createElement("span");
    when.textContent = new Date(r.created_at).toLocaleString("ko-KR");
    const st = document.createElement("span");
    st.className = "badge";
    st.textContent = STATUS_LABEL[r.status] || r.status;
    a.append(name, when, st);
    el.append(a);
  }
}

// ---- 업로드 ----
function checkFile(file) {
  if (!file) return "파일을 선택하세요.";
  const isPdf = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
  if (!isPdf) return "PDF 파일만 업로드할 수 있습니다.";
  if (file.size > MAX_BYTES) return "파일 용량이 30MB를 넘습니다.";
  if (file.size === 0) return "빈 파일입니다.";
  return null;
}

export function initUpload({ root, historyEl }) {
  root.innerHTML = `
    <div class="dropzone" id="dz" tabindex="0" role="button" aria-label="PDF 파일 선택">
      <p><strong>PDF를 여기로 끌어다 놓거나 클릭해서 선택</strong></p>
      <p class="hint">PDF 전용 · 최대 30MB · 최대 100페이지</p>
      <input type="file" id="file" accept="application/pdf,.pdf" hidden>
    </div>
    <div class="fields">
      <label class="field">회사명 (선택)<input class="input" id="company" maxlength="100"></label>
      <label class="field">웹사이트 (선택)<input class="input" id="website" type="url" placeholder="https://"></label>
    </div>
    <div class="progress" id="progress" hidden><div class="bar"></div></div>
    <p class="msg" id="msg" role="alert"></p>
    <div id="preview" hidden>
      <h3 class="preview-title">업로드한 덱 <span id="pcount"></span></h3>
      <div id="thumbs"></div>
      <div class="extract-bar">
        <button type="button" class="btn btn-primary" id="extract-btn">추출 시작</button>
        <span class="msg" id="extract-msg" role="status"></span>
      </div>
      <div id="extraction"></div>
    </div>`;

  const dz = root.querySelector("#dz");
  const input = root.querySelector("#file");
  const msg = root.querySelector("#msg");
  const progress = root.querySelector("#progress");
  const bar = progress.querySelector(".bar");

  const setMsg = (text, isError = true) => {
    msg.textContent = text || "";
    msg.classList.toggle("error", isError);
  };

  let currentRun = null;
  const extractBtn = root.querySelector("#extract-btn");
  const extractMsg = root.querySelector("#extract-msg");
  extractBtn.addEventListener("click", async () => {
    if (!currentRun) return;
    extractBtn.disabled = true;
    extractMsg.classList.remove("error");
    extractMsg.textContent = "추출 중… 덱 길이에 따라 1~2분 걸릴 수 있습니다.";
    try {
      const result = await runExtract(currentRun);
      setHistoryStatus(currentRun, "extracted");
      renderHistory(historyEl);
      extractMsg.textContent = "추출 완료";
      renderExtraction(root.querySelector("#extraction"), result);
    } catch (e) {
      extractMsg.classList.add("error");
      extractMsg.textContent = e.message;
    } finally {
      extractBtn.disabled = false;
    }
  });

  async function handle(file) {
    setMsg("");
    const err = checkFile(file);
    if (err) return setMsg(err);

    root.querySelector("#preview").hidden = true;
    root.querySelector("#extraction").innerHTML = "";
    extractMsg.textContent = "";
    progress.hidden = false;
    bar.style.width = "0%";
    setMsg("업로드 중…", false);
    try {
      const res = await uploadDeck(
        file,
        { company_name: root.querySelector("#company").value, website_url: root.querySelector("#website").value },
        (p) => (bar.style.width = `${Math.round(p * 100)}%`)
      );
      addHistory({
        run_id: res.run_id,
        company_name: root.querySelector("#company").value.trim(),
        filename: file.name,
        created_at: new Date().toISOString(),
        status: "uploaded",
        page_count: res.page_count,
      });
      currentRun = res.run_id;
      renderHistory(historyEl);
      setMsg("업로드 완료. 페이지를 클릭하면 크게 볼 수 있습니다.", false);

      await loadDeck(`/api/runs/${res.run_id}/deck.pdf`);
      root.querySelector("#preview").hidden = false;
      root.querySelector("#pcount").textContent = `(${res.page_count}쪽)`;
      await renderThumbnails(root.querySelector("#thumbs"));
    } catch (e) {
      setMsg(e.message || "업로드 중 오류가 발생했습니다.");
    } finally {
      progress.hidden = true;
    }
  }

  dz.addEventListener("click", () => input.click());
  dz.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      input.click();
    }
  });
  input.addEventListener("change", () => {
    const f = input.files[0];
    input.value = "";
    handle(f);
  });
  ["dragenter", "dragover"].forEach((t) =>
    dz.addEventListener(t, (e) => {
      e.preventDefault();
      dz.classList.add("over");
    })
  );
  ["dragleave", "drop"].forEach((t) =>
    dz.addEventListener(t, (e) => {
      e.preventDefault();
      dz.classList.remove("over");
    })
  );
  dz.addEventListener("drop", (e) => handle(e.dataTransfer.files[0]));

  renderHistory(historyEl);
}
