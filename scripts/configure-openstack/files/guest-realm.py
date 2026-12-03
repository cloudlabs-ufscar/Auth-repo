#!/usr/bin/env python3
"""Aplica no realm `convidados` ja existente o que o schema-convidados.json so
aplica num banco novo (o --import-realm ignora realm que ja existe).

Roda no host do Keycloak (idp.maas), chamando o kcadm de dentro do container.
Le o usuario e a senha do admin do `master` pelo stdin (uma linha cada), nunca
pela linha de comando. Idempotente: rodar de novo nao muda nada.

  1. IdP google com syncMode=FORCE (nome e e-mail voltam do Google a cada login)
     e hostedDomain = HOSTED_DOMAINS (o Keycloak recusa conta de outro dominio
     pelo claim `hd`; o mapping do Keystone confere de novo pelo e-mail).
  2. User profile: e-mail e username so o admin edita (o account console do
     aluno mostra, mas nao deixa trocar). O Keystone identifica o aluno pelo
     e-mail, entao ele tem que ser sempre o que o Google mandou.
  3. Default roles sem `manage-account`: o aluno nao edita perfil nem desfaz o
     vinculo com o Google.
  4. Browser flow `convidados-browser`: sessao existente (cookie) ou vai direto
     pro Google. Sem formulario de usuario/senha.
  5. Usuarios locais (sem vinculo com o Google): lista; com --apagar-locais,
     apaga. No realm de convidados todo aluno legitimo vem do Google.

Uso: printf '%s\\n%s\\n' "$ADMIN" "$SENHA" | python3 guest-realm.py [--apagar-locais]
"""

import json
import subprocess
import sys

REALM = "convidados"
IDP = "google"
# Mesma lista do convidados-mapping.json e do schema-convidados.json.
HOSTED_DOMAINS = "estudante.ufscar.br,ufscar.br"
FLOW = "convidados-browser"
FLOW_DESC = "Login so pelo Google: sessao existente ou redireciona direto, sem formulario de senha"
REDIRECTOR_CFG = "convidados-google"
ADMIN_ONLY = ("email", "username")
KCADM = ["docker", "exec", "-i", "keycloak", "/opt/keycloak/bin/kcadm.sh"]


def kc(*args, body=None):
    """kcadm com o realm; devolve o JSON da saida (ou None se vazia)."""
    cmd = KCADM + list(args) + ["-r", REALM]
    if body is not None:
        cmd += ["-f", "-"]
    res = subprocess.run(
        cmd,
        input=json.dumps(body) if body is not None else "",
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        sys.exit(f"kcadm {' '.join(args)} falhou: {res.stderr.strip()}")
    out = res.stdout.strip()
    return json.loads(out) if out.startswith(("{", "[")) else None


def login(user, password):
    subprocess.run(
        ["docker", "exec", "-i", "keycloak", "bash", "-c",
         'read -r U; read -r P; /opt/keycloak/bin/kcadm.sh config credentials '
         '--server http://localhost:8080 --realm master --user "$U" --password "$P" >/dev/null'],
        input=f"{user}\n{password}\n", text=True, check=True,
    )


def logout():
    subprocess.run(["docker", "exec", "keycloak", "bash", "-c", "rm -f ~/.keycloak/kcadm.config"],
                   check=False)


def idp_google():
    idp = kc("get", f"identity-provider/instances/{IDP}")
    want = {"syncMode": "FORCE", "hostedDomain": HOSTED_DOMAINS}
    diff = {k: v for k, v in want.items() if idp["config"].get(k) != v}
    if not diff:
        return "ja estava"
    # O GET devolve o clientSecret mascarado; o Keycloak mantem o valor salvo
    # quando o PUT traz a mascara de volta.
    notes = [f"{k}: {idp['config'].get(k)} -> {v}" for k, v in diff.items()]
    idp["config"].update(diff)
    kc("update", f"identity-provider/instances/{IDP}", "--no-merge", body=idp)
    return ", ".join(notes)


def profile_admin_only():
    prof = kc("get", "users/profile")
    changed = []
    for attr in prof["attributes"]:
        if attr["name"] in ADMIN_ONLY:
            perms = attr.setdefault("permissions", {})
            if perms.get("edit") != ["admin"]:
                perms["edit"] = ["admin"]
                changed.append(attr["name"])
    if changed:
        kc("update", "users/profile", "--no-merge", body=prof)
    return ("edit=admin em " + ", ".join(changed)) if changed else "ja estava"


def drop_manage_account():
    roles = kc("get-roles", "--rname", f"default-roles-{REALM}", "--cclientid", "account") or []
    if not any(r["name"] == "manage-account" for r in roles):
        return "ja estava"
    subprocess.run(KCADM + ["remove-roles", "-r", REALM, "--rname", f"default-roles-{REALM}",
                            "--cclientid", "account", "--rolename", "manage-account"],
                   check=True, capture_output=True, text=True)
    return "manage-account removido"


def browser_flow():
    flows = {f["alias"] for f in kc("get", "authentication/flows")}
    notes = []
    if FLOW not in flows:
        kc("create", "authentication/flows", body={
            "alias": FLOW, "description": FLOW_DESC, "providerId": "basic-flow",
            "topLevel": True, "builtIn": False,
        })
        for provider in ("auth-cookie", "identity-provider-redirector"):
            kc("create", f"authentication/flows/{FLOW}/executions/execution",
               body={"provider": provider})
        notes.append("fluxo criado")
    for ex in kc("get", f"authentication/flows/{FLOW}/executions"):
        if ex["requirement"] != "ALTERNATIVE":
            # PUT com a representacao inteira: so com id+requirement a
            # prioridade iria pra 0 e a ordem cookie -> google se perderia.
            ex["requirement"] = "ALTERNATIVE"
            kc("update", f"authentication/flows/{FLOW}/executions", "--no-merge", body=ex)
            notes.append(f"{ex['providerId']} ALTERNATIVE")
        if ex["providerId"] == "identity-provider-redirector" and not ex.get("authenticationConfig"):
            kc("create", f"authentication/executions/{ex['id']}/config",
               body={"alias": REDIRECTOR_CFG, "config": {"defaultProvider": IDP}})
            notes.append(f"redirector -> {IDP}")
    realm = kc("get", f"realms/{REALM}", "--fields", "browserFlow")
    if realm.get("browserFlow") != FLOW:
        subprocess.run(KCADM + ["update", f"realms/{REALM}", "-s", f"browserFlow={FLOW}"],
                       check=True, capture_output=True, text=True)
        notes.append(f"browserFlow={FLOW}")
    return ", ".join(notes) or "ja estava"


def local_users(delete):
    out = []
    for u in kc("get", "users", "--limit", "100000", "--fields", "id,username"):
        if u["username"].startswith("service-account-"):
            continue
        if kc("get", f"users/{u['id']}/federated-identity"):
            continue
        if delete:
            subprocess.run(KCADM + ["delete", f"users/{u['id']}", "-r", REALM],
                           check=True, capture_output=True, text=True)
        out.append(u["username"])
    if not out:
        return "nenhum"
    return ("apagados: " if delete else "existem (use --apagar-locais): ") + ", ".join(out)


def main():
    user = sys.stdin.readline().rstrip("\n")
    password = sys.stdin.readline().rstrip("\n")
    if not user or not password:
        sys.exit("passe o admin do master pelo stdin: usuario na 1a linha, senha na 2a")
    login(user, password)
    try:
        for name, step in (
            ("idp google", idp_google),
            ("user profile", profile_admin_only),
            ("default roles", drop_manage_account),
            ("browser flow", browser_flow),
            ("usuarios locais", lambda: local_users("--apagar-locais" in sys.argv)),
        ):
            print(f"{name}: {step()}")
    finally:
        logout()


if __name__ == "__main__":
    main()
