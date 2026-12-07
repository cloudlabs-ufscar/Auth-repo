#!/usr/bin/env python3
"""Admite os convidados de evento no OpenStack.

O primeiro login pelo IdP `keycloak-convidados` cria, via mapping
(files/convidados-mapping.json, schema 1.0), o usuario federado <email> e o
projeto <email> no dominio `convidados`, com a role `reader`. Com `reader`
nao da pra criar nada, entao a quota padrao do projeto nao chega a valer.

Este script roda pelo guest-reconciler.timer. Para cada projeto do dominio
ainda sem a tag `admitido`, e so com a admissao aberta, ele:

  1. aplica a quota de convidado (guest-quota.json: nova, cinder com quota por
     tipo de volume e tipo padrao do projeto, neutron, octavia);
  2. compartilha a rede `evento-net` com o projeto (RBAC access_as_shared);
  3. fecha o security group `default` do projeto (ver close_default_sg);
  4. poe o dono nos grupos das turmas em que o e-mail dele esta (GUEST_TEAMS_FILE,
     escrito pelo guest-team.py);
  5. da `member` ao dono (o usuario do dominio com o mesmo nome do projeto);
  6. poe a tag `admitido`.

Projetos de turma (guest-team.py) ja nascem com a tag `admitido`: nao tem dono.

Com --isolar-admitidos, roda so o passo 3 nos projetos ja admitidos (uma vez,
pra quem entrou antes dessa regra existir) e sai.

A ordem importa. O `member` so vem depois da quota, entao nunca existe janela
com a quota padrao (10 VMs, 1000 GB, 50 floating IPs). Se algo falha no meio,
a tag nao e posta e o proximo ciclo tenta de novo: todos os passos sao
idempotentes.

Credenciais: as variaveis OS_* do ambiente (admin-openrc).
Admissao: o arquivo GUEST_ADMISSION_FLAG contem "aberto" (qualquer outra
coisa, ou arquivo ausente, = fechado). Quem mexe nele e o guest-event.yml.
"""

import json
import logging
import os
import sys

import openstack

DOMAIN = os.environ.get("GUEST_DOMAIN", "convidados")
NETWORK = os.environ.get("GUEST_NETWORK", "evento-net")
FLAG = os.environ.get("GUEST_ADMISSION_FLAG", "/var/lib/guest-reconciler/evento")
QUOTA_FILE = os.environ.get("GUEST_QUOTA_FILE", "/etc/guest-reconciler/guest-quota.json")
# {"turma-<nome>": ["email", ...]}: fica so no c4 (tem e-mail de aluno).
TEAMS_FILE = os.environ.get("GUEST_TEAMS_FILE", "/var/lib/guest-reconciler/turmas.json")
TAG = "admitido"
MEMBER_ROLE = "member"

log = logging.getLogger("guest-reconciler")


def admission_open():
    try:
        with open(FLAG) as f:
            return f.read().strip() == "aberto"
    except FileNotFoundError:
        return False


def set_default_volume_type(conn, project_id, type_name):
    """Tipo de volume padrao do projeto (Cinder >= 3.62).

    Sem isso o volume do boot-por-volume cai no tipo padrao do cluster
    (`__DEFAULT__`, backend LVM do c4): o Cinder baixa e converte a imagem
    qcow2 por ~4 min e o Nova desiste em 187 s. No RBD leva ~1 min.
    """
    vtype = conn.block_storage.find_type(type_name, ignore_missing=False)
    resp = conn.block_storage.put(
        f"/default-types/{project_id}",
        json={"default_type": {"volume_type": vtype.id}},
        microversion="3.62",
    )
    resp.raise_for_status()


def apply_quota(conn, project_id, quota):
    conn.set_compute_quotas(project_id, **quota["compute"])
    # "volume" aceita tambem quota por tipo (volumes_<tipo>, gigabytes_<tipo>).
    conn.set_volume_quotas(project_id, **quota["volume"])
    if quota.get("default_volume_type"):
        set_default_volume_type(conn, project_id, quota["default_volume_type"])
    conn.network.update_quota(project_id, **quota["network"])
    if quota.get("load_balancer") and conn.has_service("load-balancer"):
        conn.load_balancer.update_quota(project_id, **quota["load_balancer"])


def share_network(conn, net, project_id):
    for rbac in conn.network.rbac_policies(object_id=net.id):
        if rbac.action == "access_as_shared" and rbac.target_project_id == project_id:
            return
    conn.network.create_rbac_policy(
        object_type="network",
        object_id=net.id,
        action="access_as_shared",
        target_project_id=project_id,
    )


OPEN_PREFIXES = (None, "0.0.0.0/0", "::/0")


def close_default_sg(conn, project_id):
    """Isola as VMs do projeto das VMs dos outros convidados na evento-net.

    A evento-net e uma L2 so pra todos os convidados: quem isola um aluno do
    outro e o security group. Nao da pra confiar no template de regras do
    `default` da nuvem (openstack default security group rule list), que os
    admins podem mudar a qualquer hora; entao sai toda regra de entrada sem
    origem restrita e ficam as padrao do Neutron: entrada so do proprio grupo
    e saida livre. O aluno ainda pode abrir a propria VM de proposito.

    Devolve quantas regras apagou (0 = ja estava fechado).
    """
    # Listar filtrando por projeto faz o Neutron criar o `default` se ainda nao existe.
    sg = next((s for s in conn.network.security_groups(project_id=project_id)
               if s.name == "default"), None)
    if sg is None:
        raise RuntimeError("projeto sem security group default")
    removed = 0
    for rule in conn.network.security_group_rules(security_group_id=sg.id, direction="ingress"):
        if (rule.remote_group_id is None and rule.remote_address_group_id is None
                and rule.remote_ip_prefix in OPEN_PREFIXES):
            conn.network.delete_security_group_rule(rule)
            removed += 1
    return removed


def load_teams():
    try:
        with open(TEAMS_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def join_teams(conn, domain, user, teams):
    """Poe o usuario nos grupos das turmas que listam o e-mail dele."""
    joined = []
    for name, emails in teams.items():
        if user.name.lower() not in emails:
            continue
        group = conn.identity.find_group(name, domain_id=domain.id)
        if group is None:
            log.warning("%s: turma %s na lista, mas sem grupo no Keystone", user.name, name)
            continue
        if not conn.identity.check_user_in_group(user, group):
            conn.identity.add_user_to_group(user, group)
        joined.append(name)
    return joined


def admit(conn, project, domain, net, member, quota, teams):
    owner = conn.identity.find_user(project.name, domain_id=domain.id)
    if owner is None:
        log.warning("%s: sem usuario dono no dominio %s, pulando", project.name, DOMAIN)
        return False
    apply_quota(conn, project.id, quota)
    share_network(conn, net, project.id)
    close_default_sg(conn, project.id)
    joined = join_teams(conn, domain, owner, teams)
    conn.identity.assign_project_role_to_user(project, owner, member)
    project.add_tag(conn.identity, TAG)
    log.info("%s: admitido (quota, %s, sg fechado, member%s)", project.name, NETWORK,
             f", turmas: {', '.join(joined)}" if joined else "")
    return True


def isolate_admitted(conn, domain):
    failed = 0
    for project in conn.identity.projects(domain_id=domain.id):
        if TAG not in (project.tags or []):
            continue
        try:
            log.info("%s: %d regra(s) de entrada aberta removida(s)",
                     project.name, close_default_sg(conn, project.id))
        except Exception:
            failed += 1
            log.exception("%s: falhou", project.name)
    return 1 if failed else 0


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    conn = openstack.connect()
    domain = conn.identity.find_domain(DOMAIN, ignore_missing=False)
    if "--isolar-admitidos" in sys.argv:
        return isolate_admitted(conn, domain)
    pending = [p for p in conn.identity.projects(domain_id=domain.id) if TAG not in (p.tags or [])]
    if not pending:
        return 0
    if not admission_open():
        log.info("admissao fechada: %d projeto(s) esperando", len(pending))
        return 0

    with open(QUOTA_FILE) as f:
        quota = json.load(f)
    net = conn.network.find_network(NETWORK, ignore_missing=False)
    member = conn.identity.find_role(MEMBER_ROLE, ignore_missing=False)
    teams = load_teams()

    failed = 0
    for project in pending:
        try:
            admit(conn, project, domain, net, member, quota, teams)
        except Exception:
            failed += 1
            log.exception("%s: falhou, tento de novo no proximo ciclo", project.name)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
