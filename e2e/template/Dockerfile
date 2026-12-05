# The "e2e" template for Quiet Robot Sandboxes: e2e (the agentic testing
# framework, npm "e2e") and its web engine (@e2e-dev/web), on the browser
# template's Playwright and Chromium, plus qr-cdp, which serves that Chromium
# over CDP through a preview link for @quietrobot/e2e.
#
# Generated from e2e/template/ by scripts/gen-template.mjs: edit the parts
# there, not this file. Build it into your organization with
#   npx @quietrobot/e2e template
# or POST /api/v1/templates with { "name": "e2e", "dockerfile": <this file> }.
#
# Everything happens in one RUN, so the build adds one layer on top of a large
# base image.
FROM quietrobot/browser

ARG E2E_VERSION=0.26.1
ARG E2E_WEB_VERSION=0.17.2

# The CLI's anonymous usage reports would only wait on a blocked network.
ENV E2E_TELEMETRY_DISABLED=1

RUN <<'QR_SETUP'
set -eu

# e2e and @e2e-dev/web in /opt/e2e, reachable from any project: `e2e` is on
# PATH, and /node_modules (the last folder Node.js looks in) links to them, so
# a config anywhere can import 'e2e' and '@e2e-dev/web' without an install. A
# project's own node_modules still wins. (/node_modules is a real folder: the
# top level of a template's file system may only gain folders.)
mkdir -p /opt/e2e /node_modules
cd /opt/e2e
printf '{"name":"qr-e2e","private":true}\n' > package.json
npm install --no-fund --no-audit --save-exact "e2e@${E2E_VERSION}" "@e2e-dev/web@${E2E_WEB_VERSION}"
npm cache clean --force
ln -s /opt/e2e/node_modules/e2e /node_modules/e2e
ln -s /opt/e2e/node_modules/@e2e-dev /node_modules/@e2e-dev
ln -s /opt/e2e/node_modules/.bin/e2e /usr/local/bin/e2e

# @e2e-dev/web pins its own playwright-core. When that Playwright's Chromium
# build is already in /opt/ms-playwright (from the browser template's
# Playwright) nothing is downloaded; otherwise the matching build is added
# next to it, and the template's own Playwright keeps its Chromium.
export PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
pw=$(cd /opt/e2e/node_modules/@e2e-dev/web && node -p "require.resolve('playwright-core/package.json')")
missing=$(node -e '
  const fs = require("fs"), path = require("path");
  const { browsers } = require(path.join(path.dirname(process.argv[1]), "browsers.json"));
  const want = browsers.filter((b) => b.name === "chromium" || b.name === "chromium-headless-shell");
  const gone = want.filter((b) => !fs.existsSync(path.join("/opt/ms-playwright", b.name.replace(/-/g, "_") + "-" + b.revision)));
  console.log(gone.map((b) => b.name).join(" "));
' "$pw")
if [ -n "$missing" ]; then
  echo "Adding the Chromium build @e2e-dev/web's Playwright needs: $missing"
  node "$(dirname "$pw")/cli.js" install $missing
else
  echo "@e2e-dev/web's Playwright uses the Chromium already installed"
fi

cat > /usr/local/bin/qr-cdp <<'QR_CDP'
#!/bin/sh
# e2e template: headless Chromium that a test runner outside the sandbox can
# drive over the Chrome DevTools Protocol (CDP).
#
#   qr-cdp start    start Chromium (DevTools on 127.0.0.1:9222) and the gateway (0.0.0.0:9223)
#   qr-cdp status   exit 0 and print the browser's /json/version once both answer
#   qr-cdp stop
#
# Reach it from outside: expose port 9223 as a private preview link and
# connect to wss://9223-<sandbox>.quietrobot.dev/devtools/browser/<id> with
# the header X-QR-Preview-Token. The gateway is there because Chromium refuses
# DevTools requests whose Host is a domain name. @quietrobot/e2e does all of
# this for you.
#
# Downloads go to /tmp/e2e-downloads. Settings: QR_CDP_ARGS (more Chromium
# flags), QR_CDP_WINDOW (default 1280,800).
set -eu
state="${QR_CDP_STATE:-/tmp/qr-cdp}"
mkdir -p "$state" /tmp/e2e-downloads
running() { [ -f "$state/$1.pid" ] && kill -0 "$(cat "$state/$1.pid")" 2>/dev/null; }
bg() { name="$1"; shift; running "$name" && return 0; setsid nohup "$@" > "$state/$name.log" 2>&1 < /dev/null & echo $! > "$state/$name.pid"; }
answers() { node -e '
  const port = process.argv[1];
  fetch(`http://127.0.0.1:${port}/json/version`, { signal: AbortSignal.timeout(2000) })
    .then((r) => r.ok ? r.text().then((t) => { process.stdout.write(t); process.exit(0); }) : process.exit(1), () => process.exit(1));
' "$1"; }
wait_for() { i=0; until answers "$1" >/dev/null 2>&1; do i=$((i + 1)); [ "$i" -gt 300 ] && { echo "$2 didn't start. Log:" >&2; tail -20 "$state/$3.log" >&2; exit 1; }; sleep 0.1; done; }
case "${1:-}" in
  start)
    dir="${PLAYWRIGHT_BROWSERS_PATH:-/opt/ms-playwright}"
    chrome="$(ls -d "$dir"/chromium-*/chrome-linux*/chrome 2>/dev/null | sort -V | tail -1)"
    [ -x "$chrome" ] || { echo "Chromium isn't installed in $dir" >&2; exit 1; }
    # Sandboxes send outbound traffic through a proxy in the VM when their
    # rules need one; Chromium doesn't read the proxy variables by itself.
    proxy="${HTTPS_PROXY:-${https_proxy:-}}"
    # The sandbox is its own microVM, so Chromium's inner sandbox is off (it
    # needs setuid or user namespaces a sandbox doesn't give). A history
    # restore from the back/forward cache emits no load event over CDP, which
    # would hang a goBack() that waits for one.
    # shellcheck disable=SC2086
    bg chromium "$chrome" --headless=new --no-sandbox --disable-gpu --disable-dev-shm-usage \
      --no-first-run --no-default-browser-check --disable-features=BackForwardCache \
      --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222 --remote-allow-origins='*' \
      --user-data-dir="$state/profile" --window-size="${QR_CDP_WINDOW:-1280,800}" \
      ${proxy:+--proxy-server="$proxy" --proxy-bypass-list="localhost;127.0.0.1;<-loopback>"} \
      ${QR_CDP_ARGS:-} about:blank
    wait_for 9222 Chromium chromium
    bg gateway node /usr/local/lib/qr-cdp-gateway.mjs
    # Wait until both answer: a command's leftover processes are stopped when
    # it returns, and one that hasn't left the command's session yet goes with them.
    wait_for 9223 "The gateway" gateway
    echo "Chromium is ready: DevTools on 127.0.0.1:9222, gateway on port 9223."
    ;;
  status)
    answers 9222 >/dev/null 2>&1 || { echo "Chromium isn't running. Run qr-cdp start." >&2; exit 1; }
    answers 9223 || { echo "The gateway isn't running. Run qr-cdp start." >&2; exit 1; }
    echo
    ;;
  stop)
    for n in gateway chromium; do [ -f "$state/$n.pid" ] && kill "$(cat "$state/$n.pid")" 2>/dev/null || true; rm -f "$state/$n.pid"; done
    echo "Stopped."
    ;;
  *) echo "usage: qr-cdp start | status | stop" >&2; exit 2 ;;
esac
QR_CDP
cat > /usr/local/lib/qr-cdp-gateway.mjs <<'QR_CDP_GATEWAY'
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
/** A WebSocket ping frame from the server: FIN, opcode 9, no payload. */
export const PING = Buffer.from([0x89, 0x00]);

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
      // Chromium's answer to the handshake goes back first. After a 101 one
      // WebSocket ping follows: DevTools says nothing until the client does,
      // and a preview link's tunnel only answers the client once the program
      // has sent a byte. The client answers with a pong, which Chromium ignores.
      let buf = Buffer.alloc(0);
      const onHead = (c) => {
        buf = Buffer.concat([buf, c]);
        const end = buf.indexOf("\r\n\r\n");
        if (end < 0) return;
        up.off("data", onHead);
        const handshake = buf.subarray(0, end + 4);
        socket.write(handshake);
        if (/^HTTP\/1\.[01] 101/.test(handshake.toString("latin1"))) socket.write(PING);
        if (buf.length > end + 4) socket.write(buf.subarray(end + 4));
        up.pipe(socket);
      };
      up.on("data", onHead);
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
QR_CDP_GATEWAY
chmod 0755 /usr/local/bin/qr-cdp
chmod 0644 /usr/local/lib/qr-cdp-gateway.mjs

chmod -R a+rX /opt/e2e /opt/ms-playwright
rm -rf /root/.cache /root/.npm
e2e --version
QR_SETUP
