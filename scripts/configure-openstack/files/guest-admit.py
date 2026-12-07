#!/usr/bin/env python3
"""Gatilho HTTP do guest-reconciler, usado pela pagina de espera do /evento.

POST /admitir roda o guest-reconciler.py uma vez e responde 204 (rodou sem
erro), 503 (falhou) ou 504 (nao terminou a tempo). Nao recebe parametro nem
le o corpo: quem decide quem entra continua sendo o reconciler (dominio
`convidados`, projetos sem a tag `admitido`, so com a admissao aberta).

Pedido que chega durante uma execucao espera a proxima, que comeca depois
dele, e todos os que estao esperando dividem essa mesma execucao. Mil cliques
viram no maximo duas execucoes seguidas. O flock e o mesmo do
guest-reconciler.service, entao o timer e o gatilho nunca rodam juntos.

Escuta so no IP interno do c4 e so atende os IPs de GUEST_ADMIT_ALLOW (o
HAProxy do idp.maas, que publica isto como /evento/admitir com rate limit).
Credenciais: as variaveis OS_* do ambiente (admin-openrc), herdadas pelo
reconciler.
"""

import http.server
import logging
import os
import subprocess
import sys
import threading
import time

BIND = os.environ.get("GUEST_ADMIT_BIND", "192.168.200.254")
PORT = int(os.environ.get("GUEST_ADMIT_PORT", "8099"))
ALLOW = set(os.environ.get("GUEST_ADMIT_ALLOW", "127.0.0.1").split())
LOCK = os.environ.get("GUEST_RECONCILER_LOCK", "/run/lock/guest-reconciler.lock")
FLOCK = os.environ.get("GUEST_FLOCK", "/usr/bin/flock")
RECONCILER = os.environ.get("GUEST_RECONCILER", "/usr/local/sbin/guest-reconciler.py")
RUN_TIMEOUT = 60
WAIT_TIMEOUT = 25

log = logging.getLogger("guest-admit")

_cond = threading.Condition()
_state = {"started": 0, "done": 0, "running": False, "ok": {}}


def run_reconciler():
    t0 = time.monotonic()
    try:
        rc = subprocess.run(
            [FLOCK, LOCK, sys.executable, RECONCILER],
            stdin=subprocess.DEVNULL,
            timeout=RUN_TIMEOUT,
        ).returncode
    except subprocess.TimeoutExpired:
        rc = "timeout"
    log.info("reconciler rc=%s em %.1f s", rc, time.monotonic() - t0)
    return rc == 0


def admit():
    """True/False = resultado de uma execucao que comecou depois do pedido;
    None = nao deu tempo."""
    deadline = time.monotonic() + WAIT_TIMEOUT
    with _cond:
        target = _state["started"] + 1
        while _state["done"] < target:
            if not _state["running"]:
                _state["started"] += 1
                _state["running"] = True
                gen = _state["started"]
                _cond.release()
                try:
                    ok = run_reconciler()
                finally:
                    _cond.acquire()
                    _state["running"] = False
                    _state["done"] = gen
                    _state["ok"][gen] = ok
                    for old in [g for g in _state["ok"] if g < gen - 20]:
                        del _state["ok"][old]
                    _cond.notify_all()
            else:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                _cond.wait(left)
        return _state["ok"].get(target, False)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "guest-admit"
    sys_version = ""

    def _reply(self, code):
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_POST(self):
        if self.client_address[0] not in ALLOW:
            return self._reply(403)
        if self.path != "/admitir":
            return self._reply(404)
        ok = admit()
        self._reply(204 if ok else 504 if ok is None else 503)

    def do_GET(self):
        if self.client_address[0] not in ALLOW:
            return self._reply(403)
        self._reply(204 if self.path == "/saude" else 404)

    def log_message(self, fmt, *args):
        log.info("%s (xff %s) %s", self.client_address[0],
                 self.headers.get("X-Forwarded-For", "-") if self.headers else "-",
                 fmt % args)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    server = http.server.ThreadingHTTPServer((BIND, PORT), Handler)
    server.daemon_threads = True
    log.info("escutando em %s:%d, atende %s", BIND, PORT, " ".join(sorted(ALLOW)))
    server.serve_forever()


if __name__ == "__main__":
    main()
