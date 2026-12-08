// The egress probe (02 EA-48; loop/proposer.py `probe_isolation`), run on the session's internal network.
// It completes a TLS handshake with the model API host (through the forwarder; no request is sent) and tries a TCP
// connection to each other host given; level `container` needs the first to succeed and every other to fail.
// Prints one JSON line: {"api": bool, "others": {"<host>": bool}}.
// Run by the host as: node -e "<this file>" <api host> <other host>...
"use strict";
const net = require("net");
const tls = require("tls");

function reach(host, secure) {
  return new Promise((resolve) => {
    let done = false;
    const sock = secure ? tls.connect({ host, port: 443, servername: host }) : net.connect({ host, port: 443 });
    const finish = (ok) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      sock.destroy();
      resolve(ok);
    };
    const timer = setTimeout(() => finish(false), 5000);
    sock.once(secure ? "secureConnect" : "connect", () => finish(true));
    sock.once("error", () => finish(false));
  });
}

(async () => {
  const [apiHost, ...others] = process.argv.slice(1);
  const result = { api: await reach(apiHost, true), others: {} };
  for (const h of others) result.others[h] = await reach(h, false);
  console.log(JSON.stringify(result));
})();
