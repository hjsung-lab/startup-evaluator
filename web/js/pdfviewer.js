// pdf.js 공용 컴포넌트. index.html / report.html에서 pdf.js(CDN)를 먼저 로드해야 한다.
// 사용: await loadDeck(url); renderThumbnails(container); openPage(n)
const pdfjsLib = window.pdfjsLib;
if (pdfjsLib) {
  pdfjsLib.GlobalWorkerOptions.workerSrc =
    "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
}

let pdfDoc = null;
let currentPage = 1;
let modal = null;

export async function loadDeck(url) {
  if (!pdfjsLib) throw new Error("pdf.js를 불러오지 못했습니다.");
  pdfDoc = await pdfjsLib.getDocument(url).promise;
  return pdfDoc.numPages;
}

async function drawPage(n, canvas, targetWidth) {
  const page = await pdfDoc.getPage(n);
  const base = page.getViewport({ scale: 1 });
  const dpr = window.devicePixelRatio || 1;
  const scale = (targetWidth / base.width) * dpr;
  const viewport = page.getViewport({ scale });
  canvas.width = viewport.width;
  canvas.height = viewport.height;
  canvas.style.width = `${viewport.width / dpr}px`;
  canvas.style.height = `${viewport.height / dpr}px`;
  await page.render({ canvasContext: canvas.getContext("2d"), viewport }).promise;
}

// 썸네일 그리드 렌더링. 클릭하면 openPage(n).
export async function renderThumbnails(container, { width = 160 } = {}) {
  container.innerHTML = "";
  container.classList.add("thumbs");
  for (let n = 1; n <= pdfDoc.numPages; n++) {
    const cell = document.createElement("button");
    cell.type = "button";
    cell.className = "thumb";
    cell.setAttribute("aria-label", `${n}페이지 열기`);
    const canvas = document.createElement("canvas");
    const label = document.createElement("span");
    label.textContent = n;
    cell.append(canvas, label);
    cell.addEventListener("click", () => openPage(n));
    container.append(cell);
    await drawPage(n, canvas, width);
  }
}

function ensureModal() {
  if (modal) return modal;
  modal = document.createElement("div");
  modal.className = "pv-modal";
  modal.hidden = true;
  modal.innerHTML = `
    <div class="pv-box" role="dialog" aria-modal="true" aria-label="페이지 미리보기">
      <div class="pv-bar">
        <button type="button" class="btn btn-ghost" data-act="prev">이전</button>
        <span class="pv-pos"></span>
        <button type="button" class="btn btn-ghost" data-act="next">다음</button>
        <button type="button" class="btn btn-ghost pv-close" data-act="close">닫기</button>
      </div>
      <div class="pv-canvas-wrap"><canvas></canvas></div>
    </div>`;
  document.body.append(modal);
  modal.addEventListener("click", (e) => {
    if (e.target === modal) closeViewer();
    const act = e.target.dataset?.act;
    if (act === "close") closeViewer();
    if (act === "prev") openPage(currentPage - 1);
    if (act === "next") openPage(currentPage + 1);
  });
  document.addEventListener("keydown", (e) => {
    if (modal.hidden) return;
    if (e.key === "Escape") closeViewer();
    if (e.key === "ArrowLeft") openPage(currentPage - 1);
    if (e.key === "ArrowRight") openPage(currentPage + 1);
  });
  return modal;
}

export function closeViewer() {
  if (modal) modal.hidden = true;
}

// 특정 페이지(1부터)를 확대 모달로 연다. Phase 3 이후 "근거 클릭"에서 재사용한다.
export async function openPage(n) {
  if (!pdfDoc) return;
  n = Math.max(1, Math.min(pdfDoc.numPages, Number(n)));
  currentPage = n;
  const m = ensureModal();
  m.hidden = false;
  m.querySelector(".pv-pos").textContent = `${n} / ${pdfDoc.numPages}`;
  m.querySelector('[data-act="prev"]').disabled = n <= 1;
  m.querySelector('[data-act="next"]').disabled = n >= pdfDoc.numPages;
  const width = Math.min(900, window.innerWidth - 64);
  await drawPage(n, m.querySelector("canvas"), width);
}
