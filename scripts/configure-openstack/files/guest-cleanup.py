#!/usr/bin/env python3
"""Encerra um evento: apaga tudo o que os convidados criaram no OpenStack.

Sem --confirmar, so lista o que seria apagado. Com --confirmar, para cada
projeto do dominio `convidados`: VMs, volumes, imagens, portas, security
groups, RBAC da evento-net, quotas, tipo de volume padrao e o proprio
projeto. Depois apaga os usuarios federados (shadow users) do dominio e as
keypairs deles, os grupos das turmas e a lista de membros das turmas
(GUEST_TEAMS_FILE, que tem e-mail de aluno).

Com --projeto <nome> (pode repetir), so aquele aluno ou turma: projeto,
usuario e grupo com esse nome (e a turma sai da lista). Se o aluno entrar de
novo, o mapping recria tudo do zero e o guest-reconciler admite de novo, se a
admissao estiver aberta (e o poe de volta nas turmas da lista).

Ficam: o dominio, a rede evento-net, a subnet e o router (servem pro proximo
evento). Os usuarios do realm `convidados` no Keycloak sao apagados pelo
guest-event.yml (-e evento=encerrar).

Seguranca: todo filtro por projeto e conferido do lado do cliente tambem
(project_id == projeto do dominio convidados). Se a API ignorar um filtro,
este script NAO sai apagando recurso dos outros projetos.

Credenciais: as variaveis OS_* do ambiente (admin-openrc).
"""

import argparse
import json
import logging
import os
import sys

import openstack

DOMAIN = "convidados"
NETWORK = "evento-net"
TEAMS_FILE = os.environ.get("GUEST_TEAMS_FILE", "/var/lib/guest-reconciler/turmas.json")

log = logging.getLogger("guest-cleanup")


def owned(items, project_id, attr="project_id"):
    return [i for i in items if getattr(i, attr, None) == project_id]


def inventory(conn, project, net):
    pid = project.id
    return {
        "servers": owned(conn.compute.servers(all_projects=True, project_id=pid), pid),
        "volumes": owned(conn.block_storage.volumes(all_projects=True, project_id=pid), pid),
        "images": owned(conn.image.images(owner=pid), pid, "owner"),
        "ports": [p for p in owned(conn.network.ports(project_id=pid), pid)
                  if not (p.device_owner or "").startswith("network:")],
        "security_groups": owned(conn.network.security_groups(project_id=pid), pid),
        "rbac": [r for r in conn.network.rbac_policies(object_id=net.id)
                 if r.target_project_id == pid] if net else [],
    }


def purge(conn, project, inv):
    for s in inv["servers"]:
        conn.compute.delete_server(s, force=True)
    for s in inv["servers"]:
        conn.compute.wait_for_delete(s, wait=600)
    # depois das VMs: volumes com delete_on_termination ja foram embora
    for v in owned(conn.block_storage.volumes(all_projects=True, project_id=project.id), project.id):
        conn.block_storage.delete_volume(v, force=True)
    for i in inv["images"]:
        conn.image.delete_image(i)
    for p in owned(conn.network.ports(project_id=project.id), project.id):
        if not (p.device_owner or "").startswith("network:"):
            conn.network.delete_port(p)
    for sg in owned(conn.network.security_groups(project_id=project.id), project.id):
        conn.network.delete_security_group(sg)
    for r in inv["rbac"]:
        conn.network.delete_rbac_policy(r)
    conn.delete_compute_quotas(project.id)
    conn.delete_volume_quotas(project.id)
    conn.network.delete_quota(project.id)
    # tipo de volume padrao do projeto (posto pelo guest-reconciler)
    conn.block_storage.delete(f"/default-types/{project.id}", microversion="3.62")
    if conn.has_service("load-balancer"):
        conn.load_balancer.delete_quota(project.id)
    conn.identity.delete_project(project)


def forget_teams(names):
    """Tira turmas da lista de membros; sem nomes, apaga o arquivo inteiro."""
    try:
        if names is None:
            os.remove(TEAMS_FILE)
            return
        with open(TEAMS_FILE) as f:
            teams = json.load(f)
    except FileNotFoundError:
        return
    left = {k: v for k, v in teams.items() if k not in names}
    if left == teams:
        return
    tmp = f"{TEAMS_FILE}.tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(left, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, TEAMS_FILE)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--confirmar", action="store_true", help="apaga de verdade (sem isso so lista)")
    ap.add_argument("--projeto", action="append", metavar="NOME",
                    help="so este aluno ou turma (projeto, usuario e grupo com esse nome); pode repetir")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    conn = openstack.connect()
    domain = conn.identity.find_domain(DOMAIN, ignore_missing=False)
    net = conn.network.find_network(NETWORK)
    projects = [p for p in conn.identity.projects(domain_id=domain.id) if p.domain_id == domain.id]
    users = [u for u in conn.identity.users(domain_id=domain.id) if u.domain_id == domain.id]
    groups = [g for g in conn.identity.groups(domain_id=domain.id) if g.domain_id == domain.id]
    if args.projeto:
        missing = (set(args.projeto) - {p.name for p in projects} - {u.name for u in users}
                   - {g.name for g in groups})
        if missing:
            log.warning("nao achei no dominio: %s", ", ".join(sorted(missing)))
        projects = [p for p in projects if p.name in args.projeto]
        users = [u for u in users if u.name in args.projeto]
        groups = [g for g in groups if g.name in args.projeto]
    log.info("dominio %s: %d projeto(s), %d usuario(s), %d grupo(s) de turma%s", DOMAIN,
             len(projects), len(users), len(groups),
             "" if args.confirmar else " (so listando; use --confirmar)")

    failed = 0
    for project in projects:
        try:
            inv = inventory(conn, project, net)
            log.info("%s: %s", project.name, ", ".join(f"{len(v)} {k}" for k, v in inv.items()))
            if args.confirmar:
                purge(conn, project, inv)
                log.info("%s: apagado", project.name)
        except Exception:
            failed += 1
            log.exception("%s: falhou", project.name)

    for user in users:
        if not args.confirmar:
            continue
        try:
            for kp in conn.compute.keypairs(user_id=user.id):
                conn.compute.delete_keypair(kp, user_id=user.id)
            conn.identity.delete_user(user)
        except Exception:
            failed += 1
            log.exception("usuario %s: falhou", user.name)
    for group in groups:
        if not args.confirmar:
            continue
        try:
            conn.identity.delete_group(group)
        except Exception:
            failed += 1
            log.exception("grupo %s: falhou", group.name)
    if args.confirmar:
        forget_teams(set(args.projeto) if args.projeto else None)
        log.info("restam %d projeto(s), %d usuario(s) e %d grupo(s) no dominio",
                 len(list(conn.identity.projects(domain_id=domain.id))),
                 len(list(conn.identity.users(domain_id=domain.id))),
                 len(list(conn.identity.groups(domain_id=domain.id))))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
