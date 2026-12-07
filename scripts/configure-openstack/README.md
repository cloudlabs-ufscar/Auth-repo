# Automação de Federação OpenStack Keystone + Keycloak (OIDC)

Playbook Ansible idempotente para provisionamento declarativo da federação OpenID Connect (OIDC) e WebSSO no cluster OpenStack (**Stratus**), integrando o **Keycloak 26** com credenciais gerenciadas centralmente no **OpenBao HA**.

---

## 🎯 Objetivo & Princípio de Design

Infraestrutura e identidade ficam em repositórios separados:
1. **O repositório de infraestrutura base (`deploy-openstack-metal`)** gerencia o hardware, rede, Kolla-Ansible, OpenStack containers e topologia. **Nenhum segredo de autenticação nem arquivos `.client` são comitados nele**.
2. **O repositório de autenticação (`Auth-repo`)** gerencia a identidade declarativa:
   - Client `openstack-auth` (Horizon) no Keycloak com interpolação de `${env.OPENSTACK_CLIENT_SECRET:}`, e client público `openstack-cli` (device flow).
   - Resolução dinâmica do segredo armazenado no OpenBao (`secret/data/iam/openstack`).
   - Provisionamento no Keystone (Apache `mod_auth_openidc`, Identity Provider, regras de mapeamento e protocolo federado).

---

## 🛠️ O que o Playbook (`configure-openstack-oidc.yml`) faz:

1. **Obtenção Segura do Token OpenBao**:
   - Lê `-e openbao_token=...` ou a variável de ambiente `OPENBAO_TOKEN`.
   - **Não há mais token em disco**: `files/openbao-token` / `/opt/iam/.openbao-token` foram
     revogados em 2026-11-06 (junto com o AppRole `idp-deploy`). O playbook falha com mensagem
     explícita se o token estiver ausente.
   - Antes de qualquer mudança, valida o token em `/v1/auth/token/lookup-self` e falha na hora
     se estiver expirado/revogado (em vez de dar 403 no meio do play).
2. **Consulta Dinâmica ao OpenBao (KV-v2)**:
   - Consulta `http://vault.maas:8200/v1/secret/data/iam/openstack` e extrai `client_id` e `client_secret`.
3. **Descoberta Dinâmica de Metadados OIDC do Keycloak**:
   - Faz requisição GET para `https://cumulus.dc.ufscar.br:8443/realms/cloudlabs/.well-known/openid-configuration` para obter endpoints, JWKS URI e issuers oficiais.
4. **Geração Idempotente de Metadados do Apache `mod_auth_openidc`**:
   - Cria o diretório `/etc/kolla/keystone-httpd/federation/oidc/metadata` com permissão `0770 root:root`.
   - Gera os arquivos `.client`, `.conf` e `.provider` para todas as variantes de issuer URL (`cumulus.dc.ufscar.br:8443`, `cumulus.dc.ufscar.br%3A8443` e prefixo `https%3A%2F%2F`) com permissão `0660 root:root`.
   - Dispara handler para reiniciar `keystone_httpd` somente se houver alteração nos arquivos.
5. **Configuração Declarativa no Keystone via OpenStack CLI**:
   - Garante o grupo `cloudlabs-managers` no domínio `default` e concede `admin` em `system all` e no projeto `admin`. O do projeto é o que vale para usuário federado (token federado não pode ter escopo de sistema).
   - Garante o Identity Provider `keycloak` apontando para o realm `cloudlabs`.
   - Copia [`files/keycloak-mapping.json`](files/keycloak-mapping.json) e aplica com `mapping set` apenas quando o conteúdo muda. Regras: todo usuário autenticado ganha `personal-<username>` com `member` (nunca `admin`: aqui `admin` em qualquer projeto vale como cloud admin); membros de `/cloudlabs-managers` no Keycloak entram no grupo Keystone `cloudlabs-managers`.
   - Associa o protocolo federado `openid` ao mapeamento `keycloak_mapping`.
   - Não há JSON inline no YAML: a fonte da verdade é o arquivo `.json`.
   - O playbook **não** altera o `schema_version` do mapping: ele lê a versão atual e a repassa
     no `mapping set` (sem `--schema-version` o backend reseta para `1.0`). Migrar para o modo
     autoritativo (`3.0`) é um passo separado e consciente — ver
     [`Documentos/IAM/openstack-keystone-oidc-federation.md` §6.6](../../Documentos/IAM/openstack-keystone-oidc-federation.md).
6. **Convidados de evento** (desenho em
   [`Documentos/IAM/convidados-e-acesso-publico.md`](../../Documentos/IAM/convidados-e-acesso-publico.md)):
   - Lê `secret/iam/openstack-convidados` e a discovery do realm `convidados`, e gera os
     `.client/.conf/.provider` desse issuer (mesmas 3 variantes de nome).
   - Garante o domínio `convidados`, o IdP `keycloak-convidados` (nesse domínio), o mapping
     `convidados_mapping` de [`files/convidados-mapping.json`](files/convidados-mapping.json)
     (sempre **schema 1.0**: o login só acrescenta `reader`, e o `member` dado pelo
     reconciler não some) e o protocolo `openid`.
   - Garante a `evento-net` (`10.77.0.0/22`), a `evento-sub`, o `evento-router` (gateway em
     `ext`) e `rbac_policies=1000` no projeto admin.
   - Instala no alvo o [`guest-reconciler.py`](files/guest-reconciler.py) com o timer de 20 s,
     o [`guest-cleanup.py`](files/guest-cleanup.py), o [`guest-team.py`](files/guest-team.py) e a
     [`guest-quota.json`](files/guest-quota.json).
     A flag de admissão nasce `fechado` e o playbook nunca a muda: abrir e fechar é com o
     `guest-event.yml`.
   - **Não** cobre o que é config do kolla (bloco `<LocationMatch>` do IdP novo, `OIDCRedirectURI`
     relativo, `trusted_dashboard`, Horizon, `novncproxy_base_url`): ver §9 do doc.

---

## 🚀 Como Executar

### Pré-requisitos
- Acesso SSH ao nó de deploy (`os-deploy-helper`) ou bastion (`Nimbus`).
- Token do OpenBao ativo com permissão de leitura em `secret/data/iam/openstack`
  (policy `iam-reader`). Gere um token curto no **nó líder** do cofre:

  ```bash
  sudo bash -c 'BAO_ADDR=http://127.0.0.1:8200 BAO_TOKEN=$(cat /var/lib/openbao/data/root.token) \
    bao token create -policy=iam-reader -ttl=1h -field=token'
  ```

  O token vale 1h e fica registrado no audit log. **Não** salve em arquivo.
- Acesso à rede de gerência (`192.168.69.0/24`) ou túnel SOCKS5.

### Opção 1: Execução no `os-deploy-helper` (Recomendada)
```bash
# Na VM os-deploy-helper:
cd ~/ansible-scripts/configure-openstack

# `target_hosts` é obrigatório (não há default no playbook):
OPENBAO_TOKEN="<SEU_TOKEN_OPENBAO>" ansible-playbook \
  -i /home/ubuntu/deploy-openstack-metal/inventory/multinode.generated \
  -e "target_hosts=c4" \
  configure-openstack-oidc.yml
```

### Opção 2: Execução apontando diretamente para o IP do controlador (`c4`)

As tarefas do Keystone rodam em `localhost` (`delegate_to`), com `~/kolla-venv/bin/openstack` e `/etc/kolla/admin-openrc.sh`. Então esta opção também precisa ser disparada de uma máquina que tenha os dois (na prática, o `os-deploy-helper`).

```bash
ansible-playbook \
  -i "192.168.69.57," \
  -e "target_hosts=all" \
  -e "openbao_token=<SEU_TOKEN_OPENBAO>" \
  configure-openstack-oidc.yml
```

---

## 🔄 Idempotência Garantida

Na segunda execução em diante, as tarefas retornam `ok` sem alterações redundantes
(`changed=0`). As tarefas de shell do Keystone e da `evento-net` só marcam `changed`
quando criam ou corrigem algo.

---

## 🛡️ Cloud admin e WebSSO

Cloud admin é **só** quem está em `/cloudlabs-managers` no Keycloak (grupo Keystone `cloudlabs-managers` → `admin` no projeto `admin`; escopar em `OS_PROJECT_NAME=admin` para tarefas administrativas). Não há grant direto por usuário: o antigo `ensure-openstack-admin-access.yml` (que dava `admin` em system all e em todos os projetos para o `zematheus`) foi removido em 2026-11-28.

O `trusted_dashboard` do Horizon é configuração do Kolla e fica no `deploy-openstack-metal` (override do `keystone.conf`), não aqui.

## 🎟️ Eventos com convidados (`guest-event.yml`)

Abre, fecha e encerra o acesso público dos convidados. Roda da **nimbus**, que tem
`ansible-playbook` e SSH `ubuntu@` para o `idp.maas` e o `c4`:

```bash
OPENBAO_TOKEN=<token iam-reader> ansible-playbook -i inventory-evento.ini guest-event.yml -e evento=aberto
#                                                                           -e evento=fechado
#                                                                           -e evento=encerrar   # apaga tudo dos convidados
```

- **`aberto` / `fechado`**: flag do HAProxy público e reload, `enabled` do realm `convidados`
  e flag de admissão do reconciler.
- **`encerrar`**: fecha, apaga os usuários do realm e roda
  `guest-cleanup.py --confirmar` no c4.
- **Ver antes de apagar**: `guest-cleanup.py` sem `--confirmar` só lista o que
  seria apagado.
- **Turmas** (projeto compartilhado por um grupo de convidados):
  `ansible-playbook -i inventory-evento.ini guest-team.yml -e @turma.json`, com o
  `turma.json` fora do repo (tem e-mail de aluno). Ver §4.1 do doc.

Runbook completo: [`Documentos/IAM/convidados-e-acesso-publico.md` §4](../../Documentos/IAM/convidados-e-acesso-publico.md#4-runbook).

## 🔐 Rotação de Segredos

Se o client secret do OpenStack precisar ser rotacionado:
1. Gere um novo segredo no Keycloak (via GUI ou `kcadm.sh`).
2. Atualize o OpenBao (o valor vem do stdin, não fica no histórico do shell):
   ```bash
   bao kv patch secret/iam/openstack client_secret=-
   ```
3. Execute novamente o playbook `configure-openstack-oidc.yml`.
4. Os arquivos `.client` no controlador OpenStack serão atualizados e o container `keystone_httpd` será reiniciado com a nova credencial de forma transparente.
