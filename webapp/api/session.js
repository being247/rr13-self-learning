import { createSession, hasSession, noStore, safeEqual, setSessionCookie, clearSessionCookie } from "./_lib/security.js";

export default async function handler(req, res) {
  noStore(res);
  if (req.method === "GET") {
    return res.status(200).json({ authenticated: hasSession(req) });
  }
  if (req.method === "DELETE") {
    clearSessionCookie(res);
    return res.status(200).json({ ok: true });
  }
  if (req.method !== "POST") {
    res.setHeader("Allow", "GET, POST, DELETE");
    return res.status(405).json({ error: "Method not allowed" });
  }
  const password = process.env.DASHBOARD_PASSWORD || "";
  const secret = process.env.SESSION_SECRET || "";
  if (!password || !secret) return res.status(503).json({ error: "Dashboard authentication is not configured" });
  const supplied = String(req.body?.password || "");
  if (!safeEqual(supplied, password)) return res.status(401).json({ error: "Password not accepted" });
  setSessionCookie(res, createSession());
  return res.status(200).json({ authenticated: true });
}

