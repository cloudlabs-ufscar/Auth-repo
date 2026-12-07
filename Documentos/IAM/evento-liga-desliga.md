# Evento: ligar, pausar e encerrar o acesso público

> Uma página. Desenho completo: [convidados-e-acesso-publico.md](convidados-e-acesso-publico.md).

## Antes

Na **nimbus** (tem `ansible-playbook` e SSH `ubuntu@` pro idp.maas e o c4), no checkout do Auth-repo, com um token
`iam-reader` do OpenBao de 1 h em `OPENBAO_TOKEN` (como gerar: [§4 do desenho](convidados-e-acesso-publico.md#4-runbook)).

```bash
cd <checkout do Auth-repo>/scripts/configure-openstack
export OPENBAO_TOKEN=...
```

## Comandos

| Quero | Comando | Leva |
|---|---|---|
| **Abrir** | `ansible-playbook -i inventory-evento.ini guest-event.yml -e evento=aberto` | < 1 min |
| **Pausar** (entre dias do evento) | `... -e evento=fechado` | < 1 min; VMs e projetos ficam |
| **Encerrar** | `... -e evento=encerrar` | apaga **tudo** dos convidados (OpenStack e Keycloak) |

O playbook mexe em três lugares, fechando primeiro a porta da frente:

1. a flag do HAProxy (`/opt/iam/haproxy-flags/evento.map`) + reload sem derrubar conexões;
2. o realm `convidados` do Keycloak (ligado/desligado);
3. a flag de admissão do reconciler no c4 (`/var/lib/guest-reconciler/evento`).

Antes de encerrar, ver o que vai ser apagado (no c4, não apaga nada):

```bash
source ~/admin-openrc.sh && python3 /usr/local/sbin/guest-cleanup.py
```

## Conferir

```bash
U=https://cumulus.dc.ufscar.br
for p in /auth/login/ /evento /v3/projects /vnc_lite.html; do
  printf '%-15s %s\n' $p "$(curl -s -o /dev/null -w '%{http_code}' --max-time 40 $U$p)"
done
```

| Caminho | Aberto | Fechado |
|---|---|---|
| `/auth/login/` (Horizon) | 200 | 403 |
| `/evento` | 302 | 403 |
| `/v3/projects` (API do Keystone) | 403 | 403 |
| `/vnc_lite.html` (console) | 200 | 200 (só abre com o token de uso único do Nova) |

No c4: `cat /var/lib/guest-reconciler/evento` mostra `aberto` ou `fechado`.

O realm desligado aparece na saída do playbook (`realm enabled=false`). Não dá pra conferir por
`:8443/realms/convidados`: essa página responde 200 mesmo com o realm desligado.

**Testado em 07/12/2026** (`fechado` → `aberto`, em produção): fechar levou 35 s e abrir 27 s; os códigos bateram com a
tabela nos dois estados e o Horizon da VPN respondeu 200 o tempo todo. O `encerrar` não foi rodado.

## O que fica exposto

| | Aberto | Fechado |
|---|---|---|
| Horizon público | login só por SSO | 403 |
| Keystone público | só o WebSSO | 403 |
| Realm `convidados` | ligado, só Google | desligado |
| Admissão de projetos novos | sim | não |
| Console das VMs | com token | com token |
| Equipe pela VPN (`eno3.c4.os`) | igual | igual |

## Durante o evento

- Link pra divulgar: `https://cumulus.dc.ufscar.br/evento`. Manual pro aluno: [manual-do-estudante.md](manual-do-estudante.md).
- Quem entrou: `openstack project list --domain convidados --tags admitido`.
- Tirar um aluno: `python3 /usr/local/sbin/guest-cleanup.py --projeto <email> --confirmar` e apagar o usuário no realm.
- Limites e como mudar: [politica-de-limites.md](politica-de-limites.md). Algo caiu: [reiniciar-servicos.md](reiniciar-servicos.md).
