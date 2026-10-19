"""Who reaches the host's server (host/server.py): every request, the pages'
files, /api/, /runs/ and /ws alike, passes `guard` (an aiohttp middleware).

- Name (Host): this computer's own (LOCAL), the address the server is bound
  to (felix's deploy: its Tailscale IP) or a name ALLOW lists (`tailscale
  serve`'s, felix.tail8c391d.ts.net): a DNS-rebound page names a host of its
  own, never one of these.
- Origin, when there is one (a browser sends it on /ws and on POST): the
  server's own, or a name ALLOW lists: another site's page must not drive the
  machine (cross-site WebSocket hijacking).
- Peer: loopback is always let in (a page or a tool on this computer: the
  local preview, tools/felix-serve.sh's ssh tunnel), and so is the bound
  address itself (this computer by its tailnet address: the deploy's hello
  check); any other address only if ALLOW lists it (an IP or a CIDR: a laptop
  on the tailnet; the tailnet's other machines, a Pi, are not let in by being
  on it). Behind `tailscale serve` (docs/architecture.md, 主機的存取) every
  request comes from loopback, forwarded: tailscaled sets Tailscale-User-Login
  (a client's own is overwritten) and appends the client's address to
  X-Forwarded-For; a forwarded request is let in if ALLOW lists its login or
  that address, else refused (a tagged node has no login).

ALLOW is the server's configuration: SP2_ALLOW (entries separated by commas
or spaces: 100.79.106.79, 100.64.0.0/10, someone@github, a host name), or
make_app(allow=...). Unset: this computer only.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from aiohttp import web

LOCAL = {"127.0.0.1", "localhost", "::1"}  # the names this computer's pages reach the server by
LOGIN = "Tailscale-User-Login"
FORWARDED = ("X-Forwarded-For", "Forwarded", LOGIN)  # set by a proxy in front (tailscale serve)


@dataclass(frozen=True)
class Allow:
    nets: tuple = ()  # ip_network: the peers let in
    logins: frozenset = frozenset()  # Tailscale-User-Login values let in through tailscale serve
    names: frozenset = frozenset()  # host names the server is reached by besides LOCAL and its address
    bound: str | None = None  # the address it is bound to, if not loopback
    hosts: frozenset = field(default=frozenset(), compare=False)

    @classmethod
    def parse(cls, spec: str | None, bound: str | None = None) -> Allow:
        nets, logins, names = [], set(), set()
        for entry in (spec or "").replace(",", " ").split():
            if "@" in entry:
                logins.add(entry)
                continue
            try:
                nets.append(ipaddress.ip_network(entry, strict=False))
            except ValueError:
                names.add(entry.lower())
        hosts = LOCAL | names | ({bound} if bound else set())
        return cls(tuple(nets), frozenset(logins), frozenset(names), bound, frozenset(hosts))

    def _listed(self, addr: str | None) -> bool:
        ip = _ip(addr)
        return ip is not None and any(ip in n for n in self.nets)

    def why(self, request: web.Request) -> str | None:
        """Why `request` is refused, or None."""
        try:
            host = urlsplit(f"//{request.host}").hostname
        except ValueError:
            return f"host {request.host!r} is not a host name"
        if host not in self.hosts:
            return f"host {request.host} is not this computer"
        origin = request.headers.get("Origin")
        if origin is not None and urlsplit(origin).netloc != request.host and urlsplit(origin).hostname not in self.names:
            return f"origin {origin} is not this server's"
        peer = request.remote
        if _loopback(peer):
            if not any(h in request.headers for h in FORWARDED):
                return None  # this computer's own
            login = request.headers.get(LOGIN)
            client = request.headers.get("X-Forwarded-For", "").split(",")[-1]
            if login in self.logins or self._listed(client):
                return None
            return (f"{login or client.strip() or 'a forwarded client'} is not on this host's allow-list "
                    "(SP2_ALLOW: docs/architecture.md, 主機的存取)")
        if ((b := _ip(self.bound)) is not None and _ip(peer) == b) or self._listed(peer):
            return None
        return f"{peer} is not on this host's allow-list (SP2_ALLOW: docs/architecture.md, 主機的存取)"


def _ip(addr: str | None):
    """An address as the allow-list compares it (an IPv4 one mapped into IPv6: the IPv4 one), or None."""
    try:
        ip = ipaddress.ip_address((addr or "").strip().strip("[]"))
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


def _loopback(addr: str | None) -> bool:
    ip = _ip(addr)
    return ip is not None and ip.is_loopback


ALLOW = web.AppKey("allow", Allow)


@web.middleware
async def guard(request: web.Request, handler):
    if why := request.app[ALLOW].why(request):
        raise web.HTTPForbidden(text=f"{request.path}: {why}")
    return await handler(request)
