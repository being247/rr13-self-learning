import { get, put } from "@vercel/blob";
import { noStore, readBody, requireBearer, validSymbol } from "./_lib/security.js";

const timeframes = new Set(["M1", "M5", "M15", "M30", "H1", "H4", "D1"]);
const scorePath = (symbol, tf) => `rr13/scores/${tf}/${symbol}.json`;

export default async function handler(req, res) {
  noStore(res);
  if (!requireBearer(req, "RR13_SCORE_TOKEN")) return res.status(401).json({ error: "Unauthorized" });
  if (req.method === "POST") {
    let data;
    try { data = readBody(req); } catch { return res.status(400).json({ error: "Invalid JSON" }); }
    if (data?.version !== "RR13AI1" || !validSymbol(data.symbol) || !timeframes.has(data.base_tf)
      || !Number.isFinite(Number(data.generated_utc)) || !Number.isFinite(Number(data.bar_utc))
      || !["p_long", "p_short", "thr_long", "thr_short"].every((key) => Number.isFinite(Number(data[key])) && Number(data[key]) >= 0 && Number(data[key]) <= 1)) {
      return res.status(400).json({ error: "Invalid score contract" });
    }
    const score = {
      version: data.version, symbol: data.symbol, base_tf: data.base_tf,
      generated_utc: String(Math.trunc(Number(data.generated_utc))),
      bar_utc: String(Math.trunc(Number(data.bar_utc))),
      p_long: Number(data.p_long).toFixed(6), p_short: Number(data.p_short).toFixed(6),
      thr_long: Number(data.thr_long).toFixed(6), thr_short: Number(data.thr_short).toFixed(6),
    };
    try {
      await put(scorePath(score.symbol, score.base_tf), JSON.stringify(score), {
        access: "private", addRandomSuffix: false, allowOverwrite: true,
        contentType: "application/json; charset=utf-8",
      });
      return res.status(202).json({ ok: true, symbol: score.symbol, base_tf: score.base_tf });
    } catch (error) {
      console.error("score write failed", error);
      return res.status(503).json({ error: "Score storage unavailable" });
    }
  }
  if (req.method === "GET") {
    const symbol = String(req.query.symbol || ""), tf = String(req.query.base_tf || "");
    if (!validSymbol(symbol) || !timeframes.has(tf)) return res.status(400).json({ error: "symbol and base_tf are required" });
    try {
      const blob = await get(scorePath(symbol, tf), { access: "private" });
      if (!blob || blob.statusCode !== 200) return res.status(404).json({ error: "Score not found" });
      const score = JSON.parse(await new Response(blob.stream).text());
      return res.status(200).json(score);
    } catch (error) {
      console.error("score read failed", error);
      return res.status(503).json({ error: "Score storage unavailable" });
    }
  }
  res.setHeader("Allow", "GET, POST");
  return res.status(405).json({ error: "Method not allowed" });
}

