export async function getHealth() {
  const res = await fetch("/api/health");
  if (!res.ok) throw new Error("health 요청 실패");
  return res.json();
}
