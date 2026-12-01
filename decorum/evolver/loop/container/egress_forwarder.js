// The egress forwarder (02 EA-48): the only container on the session's internal network that also reaches the
// default bridge. It accepts TCP on port 443 and relays every connection to port 443 of the one host it is given,
// `proposer.api_host`. The session resolves that host name to this container (`--add-host`); any other host has
// no route. TLS passes through untouched, so the CLI checks the real host's certificate.
// Run by the host as: node -e "<this file>" <api host>
"use strict";
const net = require("net");

const host = process.argv[1];
if (!/^[A-Za-z0-9.-]+$/.test(host || "")) {
  console.error("usage: node -e <egress_forwarder.js> <api host>");
  process.exit(2);
}

const server = net.createServer((client) => {
  const upstream = net.connect(443, host);
  const close = () => {
    client.destroy();
    upstream.destroy();
  };
  client.pipe(upstream);
  upstream.pipe(client);
  for (const s of [client, upstream]) {
    s.on("error", close);
    s.on("close", close);
  }
});
server.maxConnections = 64; // a session cannot exhaust the forwarder (its container also has pids and memory limits)
server.listen(443, "0.0.0.0", () => console.log(`forwarding :443 to ${host}:443`));
