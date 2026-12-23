// Your server: it holds the API key, gives each person a sandbox of their own,
// and hands their page a token for that sandbox alone.
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import http from "node:http";
import { json } from "node:stream/consumers";
import { fileURLToPath } from "node:url";
import { Sandboxes, SandboxesError } from "@quietrobot/sandboxes";

const PORT = Number(process.env.PORT ?? 3000);
const ORIGIN = process.env.ORIGIN ?? `http://localhost:${PORT}`; // the site your page is on
const qr = new Sandboxes(); // reads QR_API_KEY

/** Each person's sandbox, and the tokens their open pages hold. Keep this in your database. */
const people = new Map();

/** Who is asking. This demo makes up a person per browser: use your own sign-in here. */
function whoIs(req, res) {
  const id = /(?:^|; )demo_user=([\w-]+)/.exec(req.headers.cookie ?? "")?.[1];
  if (id && people.has(id)) return id;
  const made = randomUUID();
  people.set(made, { tokenIds: new Set() });
  res.setHeader("Set-Cookie", `demo_user=${made}; HttpOnly; SameSite=Strict; Path=/`);
  return made;
}

/** This person's sandbox, started the first time they ask. */
function sandboxOf(person) {
  person.sandbox ??= qr.create({ timeoutSec: 3600, autoPauseSec: 300, ephemeral: true }).catch((e) => {
    person.sandbox = undefined;
    throw e;
  });
  return person.sandbox;
}

const api = {
  /** A token for the page. The API key never leaves this file. */
  async "POST /token"(person) {
    const sbx = await sandboxOf(person);
    const { id, token, expiresAt } = await sbx.tokens.create({ allow: ["terminal"], origins: [ORIGIN], expiresIn: "15m" }).catch((e) => {
      person.sandbox = undefined; // it may have reached its time limit: the next ask starts another
      throw e;
    });
    person.tokenIds.add(id);
    return { sandboxId: sbx.id, token, tokenId: id, expiresAt };
  },
  /** The page calls this while it is open, so its terminal stays open. Stop answering, and it closes. */
  async "POST /token/extend"(person, { tokenId }) {
    if (!person.tokenIds.has(tokenId)) return {}; // not a token this person was given
    const sbx = await sandboxOf(person);
    const { expiresAt } = await sbx.tokens.extend(tokenId, { expiresIn: "15m" });
    return { expiresAt };
  },
};

const lib = (name) => fileURLToPath(import.meta.resolve(name));
const files = {
  "/": [fileURLToPath(new URL("index.html", import.meta.url)), "text/html; charset=utf-8"],
  "/lib/sandbox.js": [lib("@quietrobot/sandboxes/browser"), "text/javascript"],
  "/lib/xterm.js": [lib("@xterm/xterm/lib/xterm.mjs"), "text/javascript"],
  "/lib/fit.js": [lib("@xterm/addon-fit/lib/addon-fit.mjs"), "text/javascript"],
  "/lib/xterm.css": [lib("@xterm/xterm/css/xterm.css"), "text/css"],
};

http
  .createServer(async (req, res) => {
    const file = req.method === "GET" && files[req.url];
    const call = api[`${req.method} ${req.url}`];
    try {
      if (file) return res.setHeader("Content-Type", file[1]).end(await readFile(file[0]));
      if (!call) return res.writeHead(404).end();
      const answer = await call(people.get(whoIs(req, res)), await json(req));
      res.setHeader("Content-Type", "application/json").end(JSON.stringify(answer));
    } catch (e) {
      console.error(e);
      res.writeHead(e instanceof SandboxesError && e.status ? e.status : 500, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "The terminal couldn't be opened. The server's log says why." }));
    }
  })
  .listen(PORT, "127.0.0.1", () => console.log(`Open ${ORIGIN}`));
