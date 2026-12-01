export async function getHealth() {
  const res = await fetch("/api/health");
  if (!res.ok) throw new Error("health 요청 실패");
  return res.json();
}

export async function runExtract(runId) {
  const res = await fetch(`/api/runs/${runId}/extract`, { method: "POST" });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `추출 실패 (HTTP ${res.status})`);
  return body;
}

// 업로드는 진행률 표시를 위해 XMLHttpRequest를 쓴다.
export function uploadDeck(file, { company_name = "", website_url = "" } = {}, onProgress) {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("file", file);
    form.append("company_name", company_name);
    form.append("website_url", website_url);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/runs");
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total);
    xhr.onload = () => {
      let body = {};
      try {
        body = JSON.parse(xhr.responseText);
      } catch {}
      if (xhr.status >= 200 && xhr.status < 300) return resolve(body);
      reject(new Error(body.detail || `업로드 실패 (HTTP ${xhr.status})`));
    };
    xhr.onerror = () => reject(new Error("서버에 연결할 수 없습니다."));
    xhr.send(form);
  });
}
