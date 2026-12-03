#!/usr/bin/env python3
"""Cria ou atualiza uma turma: um projeto compartilhado por um grupo de convidados.

Cada convidado ja tem o proprio projeto (<e-mail>). A turma e um projeto a
mais, `turma-<nome>` no dominio `convidados`, onde todos os membros tem
`member` por meio do grupo `turma-<nome>` do Keystone. No Horizon, o aluno
troca de projeto pelo seletor do topo.

Entrada: JSON no stdin (nunca no repo: tem e-mail de aluno)

  {"turma": "teste", "vagas": 2,
   "membros": ["fulano@estudante.ufscar.br"], "remover": []}

  turma    nome curto: minusculas, digitos e '-'
  vagas    a quota da turma e a de um convidado (guest-quota.json) vezes
           isto, so nos recursos que nao sao 0 (padrao 2)
  membros  e-mails a incluir (os mesmos dominios do convidados-mapping.json)
  remover  e-mails a tirar

Passos, na mesma ordem segura do guest-reconciler (role por ultimo):

  1. projeto `turma-<nome>`, criado com as tags `turma` e `admitido` (o
     reconciler nao mexe nele: nao tem dono);
  2. quota, compartilha a evento-net e fecha o SG `default` (as funcoes do
     guest-reconciler.py);
  3. grupo `turma-<nome>`; quem ja tem usuario (ja entrou alguma vez) entra
     no grupo agora;
  4. `member` do grupo no projeto;
  5. grava a lista em GUEST_TEAMS_FILE. Quem ainda nao entrou e posto no
     grupo pelo reconciler, na admissao.

Idempotente: rodar de novo com a mesma entrada nao muda nada. Quem ja esta
no Horizon so ve a turma no seletor depois de sair e entrar de novo.

Roda com o mesmo lock do reconciler. Apagar a turma:
guest-cleanup.py --projeto turma-<nome> --confirmar.

Credenciais: as variaveis OS_* do ambiente (admin-openrc).
"""

import fcntl
import importlib.util
import json
import logging
import os
import re
import sys

import openstack

HERE = os.path.dirname(os.path.realpath(__file__))
LOCK = os.environ.get("GUEST_LOCK", "/run/lock/guest-reconciler.lock")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
# Os mesmos dominios do convidados-mapping.json.
EMAIL_RE = re.compile(r"^[^@\s]+@(estudante\.ufscar\.br|ufscar\.br)$")
# Recursos que crescem com as vagas; o resto fica como no guest-quota.json.
SCALED = {
    "compute": ("instances", "cores", "ram"),
    "volume": ("volumes", "gigabytes"),
    "network": ("ports",),
}
MAX_VAGAS = 30

log = logging.getLogger("guest-team")


def load_reconciler():
    spec = importlib.util.spec_from_file_location(
        "guest_reconciler", os.path.join(HERE, "guest-reconciler.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse(raw):
    req = json.loads(raw)
    turma = req.get("turma", "")
    if not isinstance(turma, str) or not NAME_RE.match(turma):
        raise ValueError(f"turma invalida: {turma!r} (minusculas, digitos e '-', ate 31)")
    vagas = req.get("vagas", 2)
    if not isinstance(vagas, int) or not 1 <= vagas <= MAX_VAGAS:
        raise ValueError(f"vagas invalidas: {vagas!r} (1 a {MAX_VAGAS})")
    lists = {}
    for key in ("membros", "remover"):
        emails = req.get(key) or []
        if not isinstance(emails, list):
            raise ValueError(f"{key} tem que ser lista")
        emails = {str(e).strip().lower() for e in emails}
        bad = sorted(e for e in emails if not EMAIL_RE.match(e))
        if bad:
            raise ValueError(f"{key}: e-mail fora dos dominios aceitos: {', '.join(bad)}")
        lists[key] = emails
    both = lists["membros"] & lists["remover"]
    if both:
        raise ValueError(f"em membros e remover ao mesmo tempo: {', '.join(sorted(both))}")
    return f"turma-{turma}", vagas, lists["membros"], lists["remover"]


def team_quota(quota, vagas):
    out = json.loads(json.dumps(quota))
    for section, keys in SCALED.items():
        for key in keys:
            if out[section].get(key):
                out[section][key] *= vagas
    return out


def ensure_project(conn, domain, name):
    project = conn.identity.find_project(name, domain_id=domain.id)
    if project is None:
        project = conn.identity.create_project(
            name=name, domain_id=domain.id, tags=["turma", "admitido"],
            description="Turma de convidados (guest-team.py)")
        log.info("%s: projeto criado", name)
    elif "turma" not in (project.tags or []):
        raise RuntimeError(f"{name} existe e nao e turma (sem a tag `turma`): nao mexo")
    return project


def ensure_group(conn, domain, name):
    group = conn.identity.find_group(name, domain_id=domain.id)
    if group is None:
        group = conn.identity.create_group(
            name=name, domain_id=domain.id, description="Turma de convidados (guest-team.py)")
        log.info("%s: grupo criado", name)
    return group


def write_teams(path, teams):
    tmp = f"{path}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(teams, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        name, vagas, add, remove = parse(sys.stdin.read())
    except (ValueError, json.JSONDecodeError) as e:
        log.error("%s", e)
        return 2

    rec = load_reconciler()
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        conn = openstack.connect()
        domain = conn.identity.find_domain(rec.DOMAIN, ignore_missing=False)
        net = conn.network.find_network(rec.NETWORK, ignore_missing=False)
        member = conn.identity.find_role(rec.MEMBER_ROLE, ignore_missing=False)
        with open(rec.QUOTA_FILE) as f:
            quota = team_quota(json.load(f), vagas)

        project = ensure_project(conn, domain, name)
        rec.apply_quota(conn, project.id, quota)
        rec.share_network(conn, net, project.id)
        closed = rec.close_default_sg(conn, project.id)
        group = ensure_group(conn, domain, name)

        now, later = [], []
        for email in sorted(add):
            user = conn.identity.find_user(email, domain_id=domain.id)
            if user is None:
                later.append(email)
            elif not conn.identity.check_user_in_group(user, group):
                conn.identity.add_user_to_group(user, group)
                now.append(email)
        gone = []
        for email in sorted(remove):
            user = conn.identity.find_user(email, domain_id=domain.id)
            if user is not None and conn.identity.check_user_in_group(user, group):
                conn.identity.remove_user_from_group(user, group)
                gone.append(email)

        conn.identity.assign_project_role_to_group(project, group, member)

        teams = rec.load_teams()
        roster = (set(teams.get(name, [])) | add) - remove
        teams[name] = sorted(roster)
        write_teams(rec.TEAMS_FILE, teams)

    log.info("%s: %d vaga(s) de quota, sg default %s, member pro grupo",
             name, vagas, f"fechado ({closed} regra(s))" if closed else "ja fechado")
    log.info("%s: %d na lista; entraram agora: %d; entram no 1o login: %d; sairam: %d",
             name, len(roster), len(now), len(later), len(gone))
    for email in later:
        log.info("  ainda sem login: %s", email)
    return 0


if __name__ == "__main__":
    sys.exit(main())
