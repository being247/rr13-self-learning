import { get, list, put } from "@vercel/blob";
import { hasSession, noStore, readBody, requireBearer, validSymbol } from "./_lib/security.js";

const prefix = "rr13/trades/";
const numberOrNull = (value) => value === null || value === undefined || value === "" ? null
  : (Number.isFinite(Number(value)) ? Number(value) : null);

function validTrade(value) {
  return value && typeof value === "object"
    && typeof value.trade_id === "string" && /^[A-Za-z0-9._#-]{1,64}$/.test(value.trade_id)
    && validSymbol(value.symbol)
    && typeof value.strategy === "string" && value.strategy.length > 0 && value.strategy.length <= 48
    && ["buy", "sell"].includes(value.direction)
    && ["open", "closed"].includes(value.status)
    && Number.isFinite(Number(value.volume)) && Number(value.volume) > 0
    && Number.isFinite(Number(value.entry_price))
    && Number.isFinite(Number(value.pnl))
    && typeof value.opened_at === "string" && Number.isFinite(Date.parse(value.opened_at));
}

function tradePath(trade) {
  const opened = Date.parse(trade.opened_at);
  const reverseTime = String(9999999999999 - opened).padStart(13, "0");
  return `${prefix}${reverseTime}_${trade.symbol}_${trade.trade_id}.json`;
}

async function decodeBlob(pathname) {
  const blob = await get(pathname, { access: "private" });
  if (!blob || blob.statusCode !== 200) return null;
  return JSON.parse(await new Response(blob.stream).text());
}

export default async function handler(req, res) {
  noStore(res);
  if (req.method === "POST") {
    if (!requireBearer(req, "RR13_TRADE_TOKEN")) return res.status(401).json({ error: "Unauthorized" });
    let trade;
    try { trade = readBody(req); } catch { return res.status(400).json({ error: "Invalid JSON" }); }
    if (!validTrade(trade)) return res.status(400).json({ error: "Invalid trade record" });
    const record = {
      trade_id: trade.trade_id, symbol: trade.symbol, strategy: trade.strategy,
      direction: trade.direction, status: trade.status,
      opened_at: trade.opened_at, closed_at: trade.closed_at || null,
      volume: Number(trade.volume), entry_price: Number(trade.entry_price),
      exit_price: numberOrNull(trade.exit_price),
      pnl: Number(trade.pnl), currency: String(trade.currency || "").slice(0, 8),
      close_reason: String(trade.close_reason || "").slice(0, 80),
      stop_loss: numberOrNull(trade.stop_loss),
      take_profit: numberOrNull(trade.take_profit),
      updated_utc: String(trade.updated_utc || new Date().toISOString()),
    };
    try {
      await put(tradePath(record), JSON.stringify(record), {
        access: "private", addRandomSuffix: false, allowOverwrite: true,
        contentType: "application/json; charset=utf-8",
      });
      return res.status(202).json({ ok: true, trade_id: record.trade_id });
    } catch (error) {
      console.error("trade ingest failed", error);
      return res.status(503).json({ error: "Trade storage unavailable" });
    }
  }
  if (req.method === "GET") {
    if (!hasSession(req)) return res.status(401).json({ error: "Sign in to view trade performance" });
    const limit = Math.min(200, Math.max(1, Number.parseInt(req.query.limit || "100", 10) || 100));
    try {
      const page = await list({ prefix, limit, cursor: req.query.cursor, access: "private" });
      const trades = (await Promise.all(page.blobs.map((blob) => decodeBlob(blob.pathname)))).filter(Boolean);
      trades.sort((a, b) => String(b.opened_at).localeCompare(String(a.opened_at)));
      return res.status(200).json({ trades, cursor: page.cursor || null, hasMore: page.hasMore });
    } catch (error) {
      console.error("trade read failed", error);
      return res.status(503).json({ error: "Trade history unavailable" });
    }
  }
  res.setHeader("Allow", "GET, POST");
  return res.status(405).json({ error: "Method not allowed" });
}

