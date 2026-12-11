// Stand-in for Supabase Realtime (Phoenix protocol, broadcast only). Uses the well-known `ws` library, an independent implementation.
import { WebSocketServer } from "/home/claude/work/stockfish-nextjs/node_modules/ws/wrapper.mjs";
const wss = new WebSocketServer({ port: Number(process.argv[2] || 8899), maxPayload: 4 * 1024 * 1024 });
const topics = new Map();
let joins = 0, beats = 0;
wss.on("connection", (ws, req) => {
  ws.on("message", (raw) => {
    const m = JSON.parse(raw.toString());
    if (m.event === "phx_join") {
      if (!req.url.includes("apikey=")) return ws.send(JSON.stringify({ topic: m.topic, event: "phx_reply", ref: m.ref, payload: { status: "error", response: { reason: "no key" } } }));
      (topics.get(m.topic) || topics.set(m.topic, new Set()).get(m.topic)).add(ws); joins++;
      ws.send(JSON.stringify({ topic: m.topic, event: "phx_reply", ref: m.ref, payload: { status: "ok", response: {} } }));
    } else if (m.event === "heartbeat") { beats++; ws.send(JSON.stringify({ topic: "phoenix", event: "phx_reply", ref: m.ref, payload: { status: "ok" } })); }
    else if (m.event === "broadcast") { for (const o of topics.get(m.topic) || []) if (o !== ws && o.readyState === 1) o.send(JSON.stringify({ topic: m.topic, event: "broadcast", payload: m.payload })); }
  });
  ws.on("close", () => { for (const s of topics.values()) s.delete(ws); });
});
// tiny control port: GET /kick drops every client (to test reconnecting); GET /stats
import http from "node:http";
http.createServer((rq, rs) => { if (rq.url === "/kick") for (const c of wss.clients) c.terminate(); rs.end(JSON.stringify({ joins, beats, clients: wss.clients.size })); }).listen(Number(process.argv[2] || 8899) + 1);
console.log("fake realtime up");
