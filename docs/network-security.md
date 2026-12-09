# Mission 003 — Trusted-network hardening

## 003-A: operator and outbound-origin controls

QChain is still an educational trusted-network node. The following controls
are opt-in, except for direct HTTP transport without redirects or ambient
proxies. The default CLI and Docker workflow remain compatible.

Set QCHAIN_ADMIN_TOKEN in the node's private environment to a high-entropy
URL-safe token (32–256 characters). Set the same variable privately in the
operator CLI environment. Do not commit the value, put it in a command-line
argument or paste it into logs. The node checks Authorization: Bearer TOKEN
on POST /mine, /peers, /peers/discover and /sync. Unauthorized calls receive
401. Read routes, signed transactions and peer block propagation do not
require operator credentials. The CLI attaches the token only to explicit
administrative commands; node-to-node traffic never forwards it. A common
token for node-connect assumes both explicitly selected endpoints share it.
HTTP is plaintext; only use this on isolated trusted networks or with an
appropriately configured HTTPS reverse proxy. The token is not peer identity,
a user account system, a rate limit or a public Internet security boundary.

Restrict peer registration, discovery, persisted membership and outgoing
requests by repeating --allow-peer with exact HTTP(S) origins:

```bash
python src/node.py --port 5001 --allow-peer http://127.0.0.1:5002 --allow-peer http://127.0.0.1:5003
```

Without a list, legacy trusted-testnet origin behavior is retained.
--deny-all-peers explicitly disables outgoing peers. Restricting the list
removes previously persisted disallowed peers on startup; keep a backup if
the prior list is needed. A denied registration returns 403. The allowlist
uses canonical scheme/host/port; no wildcard or path patterns. An allowlisted
hostname trusts its DNS resolution and routing (including Docker DNS).
Use explicit IP origins where appropriate. This is not a DNS rebinding/IP
sandbox or firewall; operators must choose trustworthy destinations.

Shared JSON transport refuses redirects (including same-origin redirects)
and ignores ambient proxy environment settings. Existing deployments relying
on HTTP redirects/proxies must configure direct canonical endpoints instead.
HTTPS uses standard certificate validation. Body caps and per-call socket
timeouts remain; global request deadlines and admission budgets are not yet
implemented.

## Security review and remaining limitations

Reviewed boundaries: operator token checked before parsing protected request
bodies; constant-time comparison for ASCII candidates; no credential in
peer payload, node state or response; normalized exact origin at insertion
and at network-call boundary; no automatic redirect/proxy forwarding. Local
regressions exercise denied actions, retained peer protocol, discovery and
startup filtering, CLI credential scope, and local HTTP redirects. No
external hosts are probed. Independent security review is still required
before untrusted deployment. DNS, TLS termination, environment secret
handling, unauthenticated peer resource consumption and total request
duration remain deployment concerns. Do not expose this node publicly.

003-B covers bounded cancellable mining and lock contention. 004 covers
sync/fork resilience. Neither is claimed by this slice.
