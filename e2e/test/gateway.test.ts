// qr-cdp's gateway against a stand-in for Chromium's DevTools endpoint, which
// refuses what real Chromium refuses: a Host that isn't an IP address or
// localhost, and an Origin it wasn't told to allow.
import http from "node:http";
import net from "node:net";
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

let upstream: http.Server;
let gateway: http.Server;
let gw: number;
const seen: http.IncomingHttpHeaders[] = [];

const refuses = (h: http.IncomingHttpHeaders) => {
  const host = (h.host ?? "").replace(/:\d+$/, "");
  return !(host === "localhost" || net.isIP(host)) || h.origin !== undefined;
};

beforeAll(async () => {
  upstream = http.createServer((req, res) => {
    seen.push(req.headers);
    if (refuses(req.headers)) {
      res.writeHead(500).end("Host header is specified and is not an IP address or localhost.");
      return;
    }
    const port = (upstream.address() as AddressInfo).port;
    if (req.url === "/json/version") {
      res.writeHead(200, { "content-type": "application/json; charset=UTF-8" });
      res.end(JSON.stringify({ Browser: "Chrome/159", webSocketDebuggerUrl: `ws://127.0.0.1:${port}/devtools/browser/b-1` }));
    } else if (req.url === "/json/list") {
      res.writeHead(200, { "content-type": "application/json; charset=UTF-8" });
      res.end(
        JSON.stringify([
          {
            id: "p-1",
            devtoolsFrontendUrl: `/devtools/inspector.html?ws=127.0.0.1:${port}/devtools/page/p-1`,
            webSocketDebuggerUrl: `ws://127.0.0.1:${port}/devtools/page/p-1`,
          },
        ]),
      );
    } else {
      res.writeHead(404).end("nope");
    }
  });
  // A WebSocket stand-in: checks the handshake like Chromium, then echoes bytes.
  upstream.on("upgrade", (req, socket, head) => {
    seen.push(req.headers);
    if (refuses(req.headers)) {
      socket.end("HTTP/1.1 500 Internal Server Error\r\n\r\n");
      return;
    }
    socket.write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n");
    if (head.length) socket.write(head);
    socket.pipe(socket);
  });
  await new Promise<void>((r) => upstream.listen(0, "127.0.0.1", r));
  process.env.QR_CDP_PORT = String((upstream.address() as AddressInfo).port);
  // @ts-expect-error: a plain .mjs script with no types
  const { createGateway } = await import("../template/gateway.mjs");
  gateway = createGateway();
  await new Promise<void>((r) => gateway.listen(0, "127.0.0.1", r));
  gw = (gateway.address() as AddressInfo).port;
});
afterAll(() => {
  gateway?.close();
  upstream?.close();
});

/** A raw HTTP request to the gateway with exactly these headers. */
function get(path: string, headers: Record<string, string>): Promise<{ status: number; body: string }> {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port: gw, path, headers, setHost: false }, (res) => {
      let body = "";
      res.on("data", (c) => (body += c));
      res.on("end", () => resolve({ status: res.statusCode ?? 0, body }));
    });
    req.on("error", reject);
    req.end();
  });
}

describe("qr-cdp gateway", () => {
  const preview = { Host: "9223-sbx-abc.quietrobot.dev", Origin: "https://evil.example", "X-QR-Preview-Token": "secret" };

  it("passes a preview-link request on as 127.0.0.1 and rewrites the WebSocket URL to the link", async () => {
    const r = await get("/json/version", preview);
    expect(r.status).toBe(200);
    expect(JSON.parse(r.body).webSocketDebuggerUrl).toBe("wss://9223-sbx-abc.quietrobot.dev/devtools/browser/b-1");
    const h = seen.at(-1)!;
    expect(h.host).toBe(`127.0.0.1:${process.env.QR_CDP_PORT}`);
    expect(h.origin).toBeUndefined();
    expect(h["x-qr-preview-token"]).toBeUndefined();
  });

  it("rewrites every target in /json/list, frontend URL included", async () => {
    const [page] = JSON.parse((await get("/json/list", preview)).body);
    expect(page.webSocketDebuggerUrl).toBe("wss://9223-sbx-abc.quietrobot.dev/devtools/page/p-1");
    expect(page.devtoolsFrontendUrl).toBe("/devtools/inspector.html?wss=9223-sbx-abc.quietrobot.dev/devtools/page/p-1");
  });

  it("answers plain ws:// URLs to a client inside the sandbox", async () => {
    const r = await get("/json/version", { Host: `127.0.0.1:${gw}` });
    expect(JSON.parse(r.body).webSocketDebuggerUrl).toBe(`ws://127.0.0.1:${gw}/devtools/browser/b-1`);
  });

  it("follows X-Forwarded-Host and X-Forwarded-Proto when a proxy sets them", async () => {
    const r = await get("/json/version", { Host: "10.0.0.5:9223", "X-Forwarded-Host": "9223-sbx-abc.quietrobot.dev", "X-Forwarded-Proto": "https" });
    expect(JSON.parse(r.body).webSocketDebuggerUrl).toBe("wss://9223-sbx-abc.quietrobot.dev/devtools/browser/b-1");
  });

  it("passes WebSocket upgrades through, with the bytes that follow the handshake", async () => {
    const socket = net.connect(gw, "127.0.0.1");
    await new Promise((r) => socket.once("connect", r));
    let got = "";
    socket.on("data", (c: Buffer) => (got += c.toString("latin1")));
    // The first frame rides in the same packet as the handshake, as a fast client sends it.
    socket.write(
      "GET /devtools/browser/b-1 HTTP/1.1\r\nHost: 9223-sbx-abc.quietrobot.dev\r\nOrigin: https://x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\nX-QR-Preview-Token: secret\r\n\r\nFIRST-FRAME",
    );
    await expect.poll(() => got, { timeout: 2000 }).toContain("FIRST-FRAME");
    expect(got).toMatch(/^HTTP\/1\.1 101/);
    // A ping right after the handshake, so a preview tunnel answers before Chromium says anything.
    expect(got.indexOf("\r\n\r\n\x89\x00")).toBeGreaterThan(0);
    socket.write("SECOND");
    await expect.poll(() => got, { timeout: 2000 }).toContain("SECOND");
    socket.destroy();
    const h = seen.at(-1)!;
    expect(h.host).toBe(`127.0.0.1:${process.env.QR_CDP_PORT}`);
    expect(h.origin).toBeUndefined();
    expect(h.upgrade).toBe("websocket");
    expect(h["x-qr-preview-token"]).toBeUndefined();
  });

  it("says to run qr-cdp start when Chromium isn't there", async () => {
    const saved = process.env.QR_CDP_PORT;
    upstream.close();
    await new Promise((r) => setTimeout(r, 50));
    const r = await get("/json/version", preview);
    expect(r.status).toBe(502);
    expect(r.body).toContain("qr-cdp start");
    process.env.QR_CDP_PORT = saved;
  });
});
