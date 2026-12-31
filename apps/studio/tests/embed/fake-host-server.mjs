/* global Buffer, URL, process, console */
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";

const HTML_PATH = path.resolve(import.meta.dirname, "./fake-host.html");

function b64url(input) {
  return Buffer.from(input)
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

/**
 * Generates an ephemeral HS256 D13-format launch ticket using a runtime-only secret.
 * Never persists or commits any signing key.
 */
export function createEphemeralTicketMinter(options = {}) {
  const secret = crypto.randomBytes(32);
  const issuer = options.issuer ?? "urn:test:fake-sage-host";
  const audience = options.audience ?? "product-video-workbench-test";
  let lastTicket = null;

  return {
    mint({ role = "member", ttlSeconds = 60, acct = "demo-acct", replay = false } = {}) {
      if (replay && lastTicket) {
        return lastTicket;
      }
      const now = Math.floor(Date.now() / 1000);
      const header = b64url(JSON.stringify({ alg: "HS256", typ: "JWT" }));
      const payload = b64url(
        JSON.stringify({
          iss: issuer,
          aud: audience,
          sub: `usr_${crypto.randomBytes(6).toString("hex")}`,
          acct,
          role,
          jti: `jti_${crypto.randomBytes(10).toString("hex")}`,
          iat: now,
          exp: now + ttlSeconds,
        }),
      );
      const signingInput = `${header}.${payload}`;
      const sig = crypto
        .createHmac("sha256", secret)
        .update(signingInput)
        .digest("base64")
        .replace(/\+/g, "-")
        .replace(/\//g, "_")
        .replace(/=+$/g, "");
      const token = `${signingInput}.${sig}`;
      lastTicket = token;
      return token;
    },
  };
}

export function createFakeHostServer({ port = 0, host = "127.0.0.1" } = {}) {
  const minter = createEphemeralTicketMinter();
  const html = fs.readFileSync(HTML_PATH, "utf-8");

  const server = http.createServer((req, res) => {
    const url = new URL(req.url ?? "/", `http://${host}`);
    if (req.method === "POST" && url.pathname === "/__test__/mint-ticket") {
      const chunks = [];
      req.on("data", (c) => chunks.push(c));
      req.on("end", () => {
        let body;
        try {
          body = JSON.parse(Buffer.concat(chunks).toString("utf-8"));
        } catch {
          body = {};
        }
        const ticket = minter.mint({ replay: Boolean(body.replay) });
        res.writeHead(200, {
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": "no-store",
        });
        res.end(JSON.stringify({ ticket }));
      });
      return;
    }

    res.writeHead(200, {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
    });
    res.end(html);
  });

  return new Promise((resolve) => {
    server.listen(port, host, () => {
      const addr = server.address();
      resolve({
        server,
        url: `http://${host}:${addr.port}`,
        origin: `http://${host}:${addr.port}`,
        close: () => new Promise((done) => server.close(() => done())),
      });
    });
  });
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const port = Number(process.env.F5_HOST_PORT ?? 15486);
  const host = process.env.F5_HOST_BIND ?? "127.0.0.1";
  const instance = await createFakeHostServer({ port, host });
  console.log(`[f5-fake-host] listening on ${instance.url}`);
}
