import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { TEMPLATE_DOCKERFILE, TEMPLATE_NAME } from "../src/dockerfile.js";

const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));

describe("the e2e template", () => {
  const froms = TEMPLATE_DOCKERFILE.split("\n").filter((l) => /^FROM\s/i.test(l));

  it("builds on quietrobot/browser, from its Dockerfile alone", () => {
    expect(TEMPLATE_NAME).toBe("e2e");
    expect(froms.at(-1)).toBe("FROM quietrobot/browser");
    expect(TEMPLATE_DOCKERFILE).not.toMatch(/^(CMD|ENTRYPOINT)\b/m);
    expect(TEMPLATE_DOCKERFILE).not.toMatch(/^# syntax=/m);
    // No build context, and one layer on a large base: a single RUN, no COPY or ADD.
    expect(TEMPLATE_DOCKERFILE).not.toMatch(/^(COPY|ADD)\s/m);
    expect(TEMPLATE_DOCKERFILE.match(/^RUN\s/gm)).toHaveLength(1);
  });

  it("pins the e2e and @e2e-dev/web this package is tested with", () => {
    expect(TEMPLATE_DOCKERFILE).toContain(`ARG E2E_VERSION=${pkg.devDependencies.e2e}`);
    expect(TEMPLATE_DOCKERFILE).toContain(`ARG E2E_WEB_VERSION=${pkg.devDependencies["@e2e-dev/web"]}`);
  });

  it("carries qr-cdp and its gateway word for word", () => {
    const qrCdp = readFileSync(new URL("../template/qr-cdp", import.meta.url), "utf8").trimEnd();
    const gateway = readFileSync(new URL("../template/gateway.mjs", import.meta.url), "utf8").trimEnd();
    expect(TEMPLATE_DOCKERFILE).toContain(`cat > /usr/local/bin/qr-cdp <<'QR_CDP'\n${qrCdp}\nQR_CDP\n`);
    expect(TEMPLATE_DOCKERFILE).toContain(`cat > /usr/local/lib/qr-cdp-gateway.mjs <<'QR_CDP_GATEWAY'\n${gateway}\nQR_CDP_GATEWAY\n`);
  });

  it("starts Chromium the way a preview link needs", () => {
    for (const flag of ["--remote-debugging-address=127.0.0.1", "--remote-debugging-port=9222", "--remote-allow-origins='*'", "--proxy-server=", "--headless=new"]) {
      expect(TEMPLATE_DOCKERFILE).toContain(flag);
    }
  });
});
