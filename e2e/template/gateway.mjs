// qr-cdp's gateway: Chromium's DevTools endpoint (127.0.0.1:9222) served on
// 0.0.0.0:9223, so a preview link can reach it.
//
// Chromium answers a DevTools request only when its Host header is an IP
// address or localhost, and a preview link arrives as
// Host: 9223-sbx-<id>.quietrobot.dev. So each request and WebSocket upgrade is
// passed on with Host set to 127.0.0.1:9222 and Origin dropped (Chromium also
// runs with --remote-allow-origins=*), and the WebSocket URLs in /json answers
// are rewritten to wss://<the host the client used>/..., so a client outside
// the sandbox can follow them. Node.js standard library only.
import http from "node:http";
import net from "node:net";

const UPSTREAM_HOST = process.env.QR_CDP_HOST ?? "127.0.0.1";
const UPSTREAM_PORT = Number(process.env.QR_CDP_PORT ?? 9222);
const LISTEN_PORT = Number(process.env.QR_CDP_GATEWAY_PORT ?? 9223);
const LISTEN_HOST = process.env.QR_CDP_GATEWAY_HOST ?? "0.0.0.0";
const UPSTREAM = `${UPSTREAM_HOST}:${UPSTREAM_PORT}`;

// Never passed to Chromium: the preview token is ours, and Origin and the
// forwarding headers would only make DevTools refuse the request.
const DROP = new Set(["host", "origin", "x-qr-preview-token", "accept-encoding", "forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip"]);

/** The host the client asked for, and whether it reached us over TLS (a preview link) or plainly (127.0.0.1 inside the sandbox). */
export function publicOrigin(headers) {
  const first = (v) => (Array.isArray(v) ? v[0] : v)?.split(",")[0].trim() || undefined;
  const host = first(headers["x-forwarded-host"]) ?? first(headers.host) ?? `127.0.0.1:${LISTEN_PORT}`;
  const proto = first(headers["x-forwarded-proto"]);
  const bare = host.replace(/:\d+$/, "").replace(/^\[|\]$/g, "");
  const local = bare === "localhost" || net.isIP(bare) !== 0;
  const secure = proto ? proto === "https" || proto === "wss" : !local;
  return { host, secure };
}

/** Rewrites the WebSocket URLs in a /json answer from Chromium's address to the client's. */
export function rewriteJson(body, { host, secure }) {
  const ws = secure ? "wss" : "ws";
  const fix = (o) => {
    if (o && typeof o === "object") {
      if (typeof o.webSocketDebuggerUrl === "string") {
        const u = new URL(o.webSocketDebuggerUrl);
        o.webSocketDebuggerUrl = `${ws}://${host}${u.pathname}${u.search}`;
      }
      if (typeof o.devtoolsFrontendUrl === "string") {
        o.devtoolsFrontendUrl = o.devtoolsFrontendUrl.replace(/\bws=[^/&]+/, `${ws}=${host}`);
      }
    }
    return o;
  };
  const parsed = JSON.parse(body);
  return JSON.stringify(Array.isArray(parsed) ? parsed.map(fix) : fix(parsed));
}

function upstreamHeaders(rawHeaders) {
  const out = [];
  for (let i = 0; i < rawHeaders.length; i += 2) {
    if (!DROP.has(rawHeaders[i].toLowerCase())) out.push([rawHeaders[i], rawHeaders[i + 1]]);
  }
  out.push(["Host", UPSTREAM]);
  return out;
}

export function createGateway() {
  const server = http.createServer((req, res) => {
    const headers = upstreamHeaders(req.rawHeaders);
    const up = http.request(
      { host: UPSTREAM_HOST, port: UPSTREAM_PORT, method: req.method, path: req.url, headers: Object.fromEntries(headers.filter(([k]) => k.toLowerCase() !== "connection")) },
      (upRes) => {
        const path = (req.url ?? "").split("?")[0];
        const isJson = /^\/json(\/|$)/.test(path) && /json/.test(String(upRes.headers["content-type"] ?? "application/json"));
        if (!isJson) {
          res.writeHead(upRes.statusCode ?? 502, upRes.headers);
          upRes.pipe(res);
          return;
        }
        const chunks = [];
        upRes.on("data", (c) => chunks.push(c));
        upRes.on("end", () => {
          let body = Buffer.concat(chunks).toString("utf8");
          try {
            body = rewriteJson(body, publicOrigin(req.headers));
          } catch {
            // Not JSON after all (an error page): pass it on as it came.
          }
          const out = { ...upRes.headers, "content-length": String(Buffer.byteLength(body)) };
          delete out["transfer-encoding"];
          res.writeHead(upRes.statusCode ?? 502, out);
          res.end(body);
        });
      },
    );
    up.on("error", (e) => {
      if (!res.headersSent) res.writeHead(502, { "content-type": "text/plain" });
      res.end(`Chromium's DevTools endpoint isn't answering (${e.code ?? e.message}). Run qr-cdp start.\n`);
    });
    req.pipe(up);
  });

  // WebSocket upgrades: the handshake goes on with the same headers (Host and
  // Origin fixed), then bytes flow both ways untouched.
  server.on("upgrade", (req, socket, head) => {
    const up = net.connect(UPSTREAM_PORT, UPSTREAM_HOST, () => {
      const lines = [`${req.method} ${req.url} HTTP/1.1`, ...upstreamHeaders(req.rawHeaders).map(([k, v]) => `${k}: ${v}`)];
      up.write(lines.join("\r\n") + "\r\n\r\n");
      if (head?.length) up.write(head);
      up.pipe(socket);
      socket.pipe(up);
    });
    const close = () => {
      up.destroy();
      socket.destroy();
    };
    up.on("error", close);
    socket.on("error", close);
    up.on("close", () => socket.destroy());
    socket.on("close", () => up.destroy());
  });
  return server;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  createGateway().listen(LISTEN_PORT, LISTEN_HOST, () => {
    console.log(`qr-cdp gateway: ${LISTEN_HOST}:${LISTEN_PORT} -> ${UPSTREAM}`);
  });
}
