import { createHmac, timingSafeEqual } from "node:crypto";

export function safeEqual(a, b) {
  const left = Buffer.from(String(a || ""));
  const right = Buffer.from(String(b || ""));
  return left.length === right.length && timingSafeEqual(left, right);
}

export function requireBearer(req, envName) {
  const expected = process.env[envName] || "";
  const header = req.headers.authorization || "";
  const supplied = header.startsWith("Bearer ") ? header.slice(7) : "";
  return Boolean(expected && safeEqual(supplied, expected));
}

function signature(expiry) {
  const secret = process.env.SESSION_SECRET || "";
  return createHmac("sha256", secret).update(`rr13-session-v1:${expiry}`).digest("base64url");
}

export function createSession() {
  const expiry = Math.floor(Date.now() / 1000) + 60 * 60 * 12;
  return `${expiry}.${signature(expiry)}`;
}

export function hasSession(req) {
  const secret = process.env.SESSION_SECRET || "";
  if (!secret) return false;
  const cookies = (req.headers.cookie || "").split(";").map((part) => part.trim());
  const raw = cookies.find((part) => part.startsWith("rr13_session="))?.slice("rr13_session=".length) || "";
  const [expiryText, actual] = raw.split(".");
  const expiry = Number(expiryText);
  if (!Number.isInteger(expiry) || expiry <= Math.floor(Date.now() / 1000) || !actual) return false;
  return safeEqual(actual, signature(expiry));
}

export function setSessionCookie(res, value) {
  res.setHeader("Set-Cookie", `rr13_session=${value}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=43200`);
}

export function clearSessionCookie(res) {
  res.setHeader("Set-Cookie", "rr13_session=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0");
}

export function noStore(res) {
  res.setHeader("Cache-Control", "private, no-store, max-age=0");
  res.setHeader("Pragma", "no-cache");
}

export function readBody(req) {
  if (req.body && typeof req.body === "object") return req.body;
  if (typeof req.body === "string") return JSON.parse(req.body);
  return {};
}

export function validSymbol(value) {
  return typeof value === "string" && /^[A-Za-z0-9._#-]{1,32}$/.test(value);
}

