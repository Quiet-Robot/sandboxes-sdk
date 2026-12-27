// Private networks in the TypeScript SDK, against a stand-in for the API.
import { test } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import { Sandboxes } from "../dist/index.js";

test("create, change, leave and list", async (t) => {
  const calls = [];
  const srv = http.createServer(async (req, res) => {
    let raw = "";
    for await (const c of req) raw += c;
    calls.push([req.method, req.url, raw ? JSON.parse(raw) : null]);
    const privateNetwork = req.method === "DELETE" ? null : { name: "shop", host: "db", ports: [5432], address: "db.internal" };
    const body = req.url.endsWith("/private-networks") ? { networks: [{ name: "shop", sandboxes: [] }] } : { id: "sbx_a", status: "running", privateNetwork };
    res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify(body));
  });
  await new Promise((r) => srv.listen(0, "127.0.0.1", r));
  t.after(() => srv.close());
  const qr = new Sandboxes({ apiKey: "qr_live_test", baseUrl: `http://127.0.0.1:${srv.address().port}` });
  const s = await qr.create({ privateNetwork: { name: "shop", host: "db", ports: [5432] } });
  assert.deepEqual(calls.at(-1)[2].privateNetwork, { name: "shop", host: "db", ports: [5432] });
  assert.equal(s.info.privateNetwork.address, "db.internal");
  await s.setPrivateNetwork({ ports: [] });
  assert.equal(calls.at(-1)[0], "PUT");
  assert.match(calls.at(-1)[1], /\/sandboxes\/sbx_a\/private-network$/);
  assert.deepEqual(calls.at(-1)[2], { ports: [] });
  assert.equal((await s.setPrivateNetwork(null)).privateNetwork, null);
  assert.equal(calls.at(-1)[0], "DELETE");
  assert.equal((await qr.privateNetworks())[0].name, "shop");
});
