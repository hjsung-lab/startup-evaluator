import { openPage } from "./pdfviewer.js";

const SECTIONS = [
  ["company", "회사 개요", { name: "회사명", one_liner: "한 줄 소개", founded_year: "설립 연도", stage: "투자 단계", industry: "산업" }],
  ["team", "팀", { founders: "창업자", headcount: "인원", key_hires: "핵심 인력" }],
  ["problem", "문제", { statement: "문제 정의", target_customer: "목표 고객" }],
  ["solution", "솔루션", { description: "설명", key_features: "핵심 기능" }],
  ["market", "시장", { tam: "TAM", sam: "SAM", som: "SOM", calc_method: "산출 방식", sources: "출처" }],
  ["business_model", "비즈니스 모델", { revenue_streams: "수익원", pricing: "가격", unit_economics: "단위 경제성" }],
  ["traction", "트랙션", { revenue: "매출", customers: "고객", users: "사용자", pilots_loi: "PoC·LOI", growth_rate: "성장률", partnerships: "파트너십" }],
  ["competition", "경쟁", { competitors: "경쟁사", differentiation: "차별점" }],
  ["technology", "기술", { core_tech: "핵심 기술", tech_stack: "기술 스택", trl_evidence: "개발 단계(TRL 근거)", data_assets: "데이터 자산" }],
  ["ip", "지식재산", { patents: "특허", other_ip: "기타 IP" }],
  ["finance", "재무", { funding_history: "투자 이력", ask_amount: "요청 금액", use_of_funds: "자금 사용처", runway: "런웨이" }],
];

const SUBFIELDS = {
  founders: [["name", "이름"], ["role", "역할"], ["background", "배경"]],
  patents: [["title", "명칭"], ["status", "상태"], ["number", "번호"]],
};

const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};

function pageLinks(pages) {
  const wrap = el("span", "pages");
  for (const p of pages) {
    const b = el("button", "page-link", `p.${p}`);
    b.type = "button";
    b.title = `${p}페이지 열기`;
    b.addEventListener("click", () => openPage(p));
    wrap.append(b);
  }
  return wrap;
}

// F / FL 필드 하나를 값 + 페이지 링크 + 원문 인용으로 그린다. found=false면 "덱에 없음".
function fieldValue(f) {
  const box = el("div", "val");
  if (!f.found) {
    box.append(el("span", "badge muted", "덱에 없음"));
    return box;
  }
  if (Array.isArray(f.value)) {
    const ul = el("ul");
    f.value.forEach((v) => ul.append(el("li", null, v)));
    box.append(ul);
  } else {
    box.append(el("span", null, f.value));
  }
  box.append(pageLinks(f.pages));
  if (f.quote) box.append(el("blockquote", "quote", f.quote));
  return box;
}

function row(label, valueNode) {
  const r = el("div", "kv");
  r.append(el("div", "k", label), valueNode);
  return r;
}

function card(title) {
  const c = el("section", "ex-card");
  c.append(el("h3", null, title));
  return c;
}

export function renderExtraction(container, result) {
  const ex = result.extraction;
  container.innerHTML = "";
  container.className = "ex-grid";

  for (const [key, title, labels] of SECTIONS) {
    const c = card(title);
    for (const [field, label] of Object.entries(labels)) {
      const v = ex[key][field];
      if (SUBFIELDS[field]) {
        if (!v.length) c.append(row(label, fieldValue({ found: false })));
        v.forEach((item) => {
          const b = el("div", "val sub");
          for (const [f, l] of SUBFIELDS[field]) b.append(row(l, fieldValue(item[f])));
          c.append(row(label, b));
        });
      } else {
        c.append(row(label, fieldValue(v)));
      }
    }
    container.append(c);
  }

  const c = card(`핵심 주장 (${ex.claims.length})`);
  c.classList.add("wide");
  if (!ex.claims.length) c.append(row("주장", fieldValue({ found: false })));
  ex.claims.forEach((cl) => {
    const v = el("div", "val");
    v.append(el("span", null, cl.text), pageLinks([cl.page]));
    v.append(el("span", `badge ${cl.has_number ? "" : "muted"}`, cl.has_number ? "수치 있음" : "수치 없음"));
    v.append(el("span", `badge ${cl.has_source ? "" : "muted"}`, cl.has_source ? "출처 있음" : "출처 없음"));
    c.append(row("주장", v));
  });
  container.append(c);

  const u = result.usage || {};
  container.append(el("p", "usage",
    `${result.model}${result.mock ? " · MOCK" : ""} · 입력 ${u.input_tokens ?? "-"} / 출력 ${u.output_tokens ?? "-"} 토큰`));
}
