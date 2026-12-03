# Federação OpenStack Keystone + Keycloak (OIDC) & Horizon WebSSO

## 1. Visão Geral da Arquitetura

Este documento descreve a arquitetura, configuração, automação Ansible e validação da federação de identidade baseada em **OpenID Connect (OIDC)** entre o cluster bare-metal OpenStack (**Stratus**: nós `c4`, `c5`, `c6`) e o **Keycloak 26** (`https://cumulus.dc.ufscar.br:8443/realms/cloudlabs`).

> [!TIP]
> **Diagrama Visual Interativo**: Uma versão visual interativa deste fluxo em formato Mermaid (com suporte a zoom, dark theme e diagramas sequenciais completos) está disponível em [**`fluxo-openstack-oidc.html`**](fluxo-openstack-oidc.html).

```text
+-----------------------------------------------------------------------------------+
|                                 USUÁRIO / NAVEGADOR                               |
+-----------------------------------------------------------------------------------+
       |                                              ^                   ^
       | 1. Acessa Horizon via FQDN                   | 4. Redireciona    | 7. POST form_post
       v (http://eno3.c4.os/)                         |    para login     |    com id_token     
+----------------------+                              |                   |
|       HORIZON        | 2. Seleciona "Keycloak SSO"  |                   |
| (eno3.c4.os:80)      |--------------------------+   |                   |
+----------------------+                          |   |                   |
                                                  v   |                   |
+-------------------------------------------------------------+           |
|                          KEYSTONE                           |           |
|  +-------------------------------------------------------+  |           |
|  | Container keystone_httpd (Apache + mod_auth_openidc)  |--+           |
|  | Escuta em eno3.c4.os:5000                             |              |
|  +-------------------------------------------------------+              |
|                             |                                           |
|                             | 3. mod_auth_openidc intercepta e          |
|                             |    envia auth request                     |
|                             v                                           |
|               +-----------------------------------------+               |
|               |          KEYCLOAK 26 (IdP)              |               |
|               |  https://cumulus.dc.ufscar.br:8443/     |               |
|               |  Realm: cloudlabs                       |               |
|               +-----------------------------------------+               |
|                             |                                           |
|                             | 5. Autentica e redireciona                |
|                             |    com ID Token / Code                    |
|                             v                                           |
|  +-------------------------------------------------------+              |
|  | Container keystone_httpd                              |              |
|  | - Valida assinatura do JWT via JWKS                  |              |
|  | - Extrai claims e seta variáveis de ambiente          |              |
|  +-------------------------------------------------------+              |
|                             |                                           |
|                             | 6. Repassa via protocolo binário uwsgi    |
|                             v    com variáveis OIDC-*                   |
|  +-------------------------------------------------------+              |
|  | Container keystone (uWSGI interno em 127.0.0.1:5001)  |--------------+
|  | - Avalia keycloak_mapping (files/keycloak-mapping.json) |
|  | - Cria personal-<user> e resolve grupos/roles         |
|  +-------------------------------------------------------+
+-----------------------------------------------------------------------------------+
```

---

## 2. Topologia de Rede & Convenções de Nomes

* **Controlador OpenStack (`c4.os`)**:
  * `eno1` (`192.168.69.0/24`): Rede de gerência PXE/MAAS. As APIs públicas **não** respondem aqui.
  * `eno2`: Rede externa pública (Floating IPs do provider network `br-ex`).
  * `eno3` (`192.168.200.254`): Rede interna de APIs e túneis Geneve/OVN. As portas `80` (Horizon) e `5000` (Keystone/Apache) escutam exclusivamente aqui.
  * **Regra de FQDN**: O acesso sempre deve utilizar **`eno3.c4.os`** (e nunca o IP cru nem `c4.os`, que resolve para a interface PXE).
* **Computes (`c5.os`, `c6.os`)**: Rodam as VMs de produção e não executam containers de Keystone ou Horizon.
* **Host `idp.maas`** (`192.168.69.6`, público `200.18.99.87`): roda o Keycloak atrás do HAProxy (TLS em `:8443`, certificado Let's Encrypt de `cumulus.dc.ufscar.br`).
* **VM `os-deploy-helper` (Nimbus)**: Hospeda o repositório `deploy-openstack-metal` e executa os comandos do `kolla-ansible`.
* **Caminho público (desde 2026-11-28)**: o `idp.maas` também publica Horizon, WebSSO do
  Keystone e console na **443** (`https://cumulus.dc.ufscar.br/` em teste,
  `https://cloudlabs.dc.ufscar.br/` depois), só com o evento aberto. Para isso o
  `keystone_httpd` usa `OIDCRedirectURI /redirect_uri` **relativo** e
  `OIDCXForwardedHeaders X-Forwarded-Host X-Forwarded-Proto`. Pela VPN o `redirect_uri`
  continua `http://eno3.c4.os:5000/redirect_uri`; pelo caminho público vira
  `https://cumulus.dc.ufscar.br/redirect_uri`, e os dois estão nos `redirectUris` do
  `openstack-auth`. Login por senha local ("Keystone Credentials") é bloqueado no caminho
  público. Detalhes, segundo IdP (`keycloak-convidados`) e mudanças do kolla a portar:
  [convidados-e-acesso-publico.md](convidados-e-acesso-publico.md).

---

## 3. Separação de Responsabilidades

A infraestrutura do OpenStack e a identidade ficam em repositórios separados:

```
+------------------------------------+      +------------------------------------+
|       deploy-openstack-metal       |      |             Auth-repo              |
|   (Infraestrutura Kolla-Ansible)   |      |     (Identidade e Governança)      |
+------------------------------------+      +------------------------------------+
| • Kolla globals.yml                |      | • schema-keycloak.json             |
| • Inventário multinode             |      | • configure-openstack-oidc.yml     |
| • Configuração de rede & containers|      | • fetch-secrets.yml                |
| • Zero segredos no Git             |      | • Zero segredos no Git             |
| • Sem arquivos .client comitados   |      | • Integração com OpenBao HA        |
+------------------------------------+      +------------------------------------+
                   \                                      /
                    \                                    /
                     v                                  v
            +----------------------------------------------------+
            |            OpenBao HA (vault.maas:8200)            |
            |         Path: secret/data/iam/openstack            |
            |     Segredo centralizado: client_id & secret       |
            +----------------------------------------------------+
```

1. **`deploy-openstack-metal`**: Focado unicamente na infraestrutura base do OpenStack (rede, armazenamento Ceph, containers Kolla, Horizon). **Nenhum segredo de autenticação nem arquivos `.client` são mantidos no histórico Git**.
2. **`Auth-repo`**: Centraliza a definição de identidade:
   - Configura os clients `openstack-auth` (Horizon/WebSSO) e `openstack-cli` (CLI, público) no Keycloak de forma declarativa.
   - Fornece o playbook Ansible `configure-openstack-oidc.yml` que consulta o OpenBao em tempo de execução e gera os arquivos `.client` no filesystem do controlador `c4` com permissões restritas.
3. **`OpenBao HA` (`vault.maas:8200`)**: Atua como fonte única da verdade para a credencial `client_secret`.

---

## 4. Configuração Declarativa no Keycloak (`schema-keycloak.json`)

Dois clients em `scripts/ansible-iam/roles/deploy/files/schema-keycloak.json`, com os mesmos protocol mappers:

| Client | Tipo | Uso | Fluxos |
| :--- | :--- | :--- | :--- |
| `openstack-auth` | confidencial (`${env.OPENSTACK_CLIENT_SECRET:}`) | Horizon/WebSSO via `mod_auth_openidc` | standard + implicit (o Apache usa `OIDCResponseType id_token`) + direct grant |
| `openstack-cli` | **público**, sem segredo | CLI `openstack` (device flow) | só `oauth2.device.authorization.grant.enabled` |

```json
{
  "clientId": "openstack-auth",
  "publicClient": false,
  "clientAuthenticatorType": "client-secret",
  "secret": "${env.OPENSTACK_CLIENT_SECRET:}",
  "redirectUris": [
    "http://192.168.200.254/auth/websso/",
    "http://eno3.c4.os:5000/redirect_uri",
    "http://192.168.200.254:5000/redirect_uri",
    "http://eno3.c4.os/auth/websso/",
    "http://eno3.c4.os:5000/v3/auth/OS-FEDERATION/websso/openid/redirect"
  ],
  "standardFlowEnabled": true,
  "implicitFlowEnabled": true,
  "directAccessGrantsEnabled": true,
  "protocolMappers": [
    { "name": "groups", "protocolMapper": "oidc-group-membership-mapper",
      "config": { "full.path": "false", "claim.name": "groups", "multivalued": "true", "...": "..." } },
    { "name": "cloudlabs_role", "protocolMapper": "oidc-usermodel-attribute-mapper",
      "config": { "user.attribute": "openstack_role", "claim.name": "cloudlabs_role", "jsonType.label": "String", "...": "..." } }
  ]
}
```

O grupo `/cloudlabs-managers` carrega o atributo de grupo que alimenta a claim:

```json
{ "name": "cloudlabs-managers", "path": "/cloudlabs-managers",
  "attributes": { "openstack_role": ["manager"] }, "subGroups": [] }
```

### Características Críticas:
* **Interpolação Segura de Segredos**: `"secret": "${env.OPENSTACK_CLIENT_SECRET:}"` carrega a chave da variável de ambiente injetada pelo Docker Compose. Nenhum segredo fica no JSON do Git. Atenção: o `--import-realm` ignora realm que já existe, então em produção o segredo vale o que está no Keycloak; o env só conta num realm novo.
* **Claim string `cloudlabs_role`, derivada do grupo**: o `oidc-usermodel-attribute-mapper` lê o atributo `openstack_role` no usuário **e nos grupos dele** (`KeycloakModelUtils.resolveAttribute`) e o publica como claim `cloudlabs_role`. Estar em `/cloudlabs-managers` → `cloudlabs_role: "manager"` no token; sair do grupo → a claim some no próximo token. Nenhum usuário deve ter `openstack_role` como atributo próprio.
* **Por que `openstack_role` e não `cloudlabs_role` como nome do atributo**: o mapper hardcoded antigo gravou `cloudlabs_role=manager` em alguns usuários (`n-qber`, `gdefaria`). Como o realm não declara esse atributo no user profile (unmanaged), ele fica oculto na API admin e o user mapper ainda o leria antes do grupo. Trocar o nome do atributo de origem deixa esse resto sem efeito, sem mexer no user profile.
* **Por que string e não `groups`**: o Keystone decide pelo `OIDC-cloudlabs_role` porque, nos testes de 2026-11, o claim multi-valorado `groups` não chegou ao environment do Keystone (ver §11.1). O mapper `groups` continua no token para uso futuro.
* **CLI sem segredo**: o `openstack-cli` é público e usa PKCE (`S256`), então o `client_secret` do `openstack-auth` não precisa ser distribuído para ninguém.

> [!CAUTION]
> **Não usar IdP mappers "hardcoded" para autorização.** Até 2026-11-28 o IdP `github` tinha `oidc-hardcoded-group-idp-mapper` (`/cloudlabs-managers`) e `hardcoded-attribute-idp-mapper` (`cloudlabs_role=manager`). Isso põe **todo** membro da org GitHub no grupo de cloud admin, e o atributo gravado no usuário não sai quando ele é removido do grupo. Os dois mappers foram removidos.

---

## 5. Gestão Centralizada de Segredos no OpenBao

O segredo do client `openstack-auth` reside no cofre OpenBao sob o motor KV-v2:

* **Endpoint**: `http://vault.maas:8200/v1/secret/data/iam/openstack`
* **Formato do Dado**:
  ```json
  {
    "data": {
      "client_id": "openstack-auth",
      "client_secret": "<SECRET_GERADO>"
    }
  }
  ```

### Integração com a Pipeline CI/CD (GitHub Actions)
No pipeline de deploy do IAM ([`.github/workflows/deploy.yml`](../../.github/workflows/deploy.yml)):
1. O Ansible executa `tasks/first-deploy.yml` que importa `roles/deploy/tasks/fetch-secrets.yml`.
2. O `fetch-secrets.yml` consulta `http://vault.maas:8200/v1/secret/data/iam/openstack` com um token `iam-reader` de 15 min, obtido trocando o JWT OIDC do GitHub Actions no OpenBao (ou `-e openbao_token=...` numa execução manual). Não há token em disco.
3. O valor obtido é repassado para `docker-compose.yml.j2` como `OPENSTACK_CLIENT_SECRET: "{{ openstack_client_secret }}"`.
4. **Impacto**: Nenhuma secret adicional de OpenStack precisa ser cadastrada nas configurações do GitHub Actions!

---

## 6. Entidades Federadas e RBAC no Keystone

### 6.1. Projeto Pessoal por Usuário
Não existe mais um projeto compartilhado obrigatório. O mapping cria `personal-<username>` no primeiro login, com o próprio usuário como **`member`**. Ninguém fica sem projeto (e sem o 401 no primeiro acesso).

> [!CAUTION]
> **Nunca dar `admin` em projeto para usuário comum.** Neste deployment (Kolla 2026.1, políticas padrão), `role:admin` em **qualquer** projeto vale como admin da cloud inteira: Nova e Keystone tratam `admin` como global (`GET /v3/users`, `server list --all-projects` etc. respondem 200). Até 2026-11-28 a regra 1 dava `admin` no projeto pessoal, o que fazia de todo usuário federado um cloud admin. O `member` é suficiente para criar VMs, redes e volumes no próprio projeto.

### 6.2. Identity Provider
```bash
openstack identity provider create \
  --remote-id "https://cumulus.dc.ufscar.br:8443/realms/cloudlabs" \
  --domain default \
  --description "Keycloak SSO" \
  keycloak
```

### 6.3. Regras de Mapeamento (`files/keycloak-mapping.json`)
As regras vivem em [`scripts/configure-openstack/files/keycloak-mapping.json`](../../scripts/configure-openstack/files/keycloak-mapping.json). O playbook só copia o arquivo e roda `mapping set` quando o conteúdo muda — não há JSON inline no YAML.

Duas regras independentes (o mapeamento é aditivo):

```json
[
  {
    "local": [
      {
        "user": { "name": "{0}" },
        "projects": [
          { "name": "personal-{0}", "roles": [{ "name": "member" }] }
        ]
      }
    ],
    "remote": [{ "type": "OIDC-preferred_username" }]
  },
  {
    "local": [
      {
        "user": { "name": "{0}" },
        "group": { "name": "cloudlabs-managers", "domain": { "id": "default" } }
      }
    ],
    "remote": [
      { "type": "OIDC-preferred_username" },
      { "type": "OIDC-cloudlabs_role", "any_one_of": ["manager"] }
    ]
  }
]
```

- **Regra 1 (incondicional):** todo usuário autenticado ganha o projeto `personal-<username>` com `member`. O Keystone cria o projeto sob demanda (`handle_projects_from_mapping`).
- **Regra 2 (`cloudlabs_role=manager`):** adiciona o usuário ao grupo Keystone `cloudlabs-managers`, que tem `admin` no projeto **`admin`** (é isso que dá cloud admin na prática, ver §6.7) e também em `system all`. A claim só existe para quem está em `/cloudlabs-managers` no Keycloak (atributo de grupo, §4).
- O `openstack-project` não é mais referenciado pelo mapping.

> [!IMPORTANT]
> **Por que a condição é `OIDC-cloudlabs_role` e não `OIDC-groups`?**
> O `mod_auth_openidc` só repassa ao WSGI environment claims **string**. Claims multi-valorados
> (arrays, como `groups`) são silenciosamente descartados — verificado em produção: o token do
> Keycloak traz `groups: ["cloudlabs-managers"]`, mas o Keystone só enxerga
> `OIDC-preferred_username`. A cadeia usada é:
> grupo `/cloudlabs-managers` (atributo de grupo `openstack_role=manager`) → protocol mapper
> `cloudlabs_role` (`oidc-usermodel-attribute-mapper`, `user.attribute=openstack_role`,
> `jsonType.label=String`, herda atributos de grupo) → claim string `cloudlabs_role` no token.

> [!NOTE]
> O mapping **não cria grupos** no Keystone (`transform_to_group_ids` ignora grupo inexistente): ele só **adiciona** o usuário a um grupo que já exista. Projetos, sim, são criados sob demanda.

### 6.4. Protocolo Federado
```bash
openstack federation protocol create \
  --identity-provider keycloak \
  --mapping keycloak_mapping \
  openid
```

### 6.5. Atribuição Dinâmica de Usuários aos Grupos
> [!IMPORTANT]
> **Por que usuários individuais (ex: `nicolas`) não são cadastrados no Git?**
> A política de RBAC é desacoplada do código-fonte. A única decisão que o administrador toma no Keycloak é **quem está em `/cloudlabs-managers`**.
> - Em `/cloudlabs-managers` → o próximo login adiciona o usuário ao grupo Keystone `cloudlabs-managers` → `admin` no projeto `admin` (cloud admin; escopar o token em `admin` para tarefas administrativas).
> - Fora do grupo → apenas `member` no próprio `personal-<username>`.
> - Tirar do grupo no Keycloak → a claim some no próximo token e, no próximo login, o Keystone tira o usuário do grupo `cloudlabs-managers` (memberships federadas são expiráveis, §11.3). Sessões/tokens já emitidos continuam valendo até expirar.
> - Nenhum grant direto por usuário (`role add --user ...`) em `system all` ou em projetos: tudo passa pelo grupo.
> - Um futuro `/cloudlabs-users` pode ser mapeado para um grupo Keystone só com `reader`, sem tocar no restante.

### 6.6. Mapping Autoritativo (`schema_version` 3.0)

O mapping tem um campo próprio, **fora** das regras:

```bash
$ openstack mapping show keycloak_mapping -f json
{ "id": "keycloak_mapping", "rules": [ ... ], "schema_version": "1.0" }
```

Versões suportadas (constantes em `keystone/federation/utils.py`):

| Versão | O que adiciona |
|---|---|
| `1.0` (default) | comportamento histórico, aditivo |
| `2.0` | `domain` opcional em `projects` |
| `3.0` | sincronização autoritativa dos **roles de projeto** + `projects_json` |

**O que muda no 3.0** (`keystone/auth/plugins/mapped.py`):

1. `update_assignments()` — em cada projeto citado no mapping, roles que o usuário
   possui mas que **não** estão na regra são **apagados**. Em `1.0` o Keystone apenas
   registra um `debug` ("*Role was removed from the IdP, but the user still has the
   permission in OpenStack. One should consider migrating to attribute mapping schema
   version 3.0*") e mantém o role.
2. `remove_left_over_project_assignments()` — projetos que o usuário tem no Keystone mas
   que **não aparecem em nenhuma regra** perdem todas as atribuições dele.

Ou seja: no 3.0 o IdP é a fonte da verdade dos roles **de projeto**. O que não está no
mapping não existe.

**O que o 3.0 NÃO toca:**

- Roles de domínio e `system all` — `retrieve_all_project_assignments()` faz
  `if not user_assignment_project: continue`, então assignment sem `project_id` é ignorado.
  O `admin` de `system all` do grupo `cloudlabs-managers` continua valendo. O `admin` do grupo no
  projeto `admin` também: é atribuição de **grupo**, e o 3.0 só mexe nas atribuições diretas do usuário.
- Memberships de grupo — `cleanup_stale_group_memberships()`
  (`keystone/identity/shadow_backends/sql.py`) já é autoritativo em qualquer versão.
- Regras com `projects` hardcoded continuam válidas: o
  `RuleProcessorForProjectJsonAttribute` só interpreta `projects` como JSON quando o valor
  é string (`"projects": "{0}"`). `personal-{0}` funciona igual no 3.0.

**Como habilitar**

Por mapping (preferível, não exige restart):

```bash
openstack mapping set keycloak_mapping \
  --rules files/keycloak-mapping.json \
  --schema-version 3.0
```

Global, em `keystone.conf` (vale para mappings criados sem versão explícita):

```ini
[federation]
attribute_mapping_default_schema_version = 3.0
```

> [!WARNING]
> `openstack mapping set` **sem** `--schema-version` envia `schema_version: null`, e o backend
> aplica `attribute_mapping_default_schema_version` (**1.0**). Ou seja: rodar
> `mapping set --rules ...` depois de migrar para 3.0 **rebaixa** o mapping de volta para 1.0,
> silenciosamente. Verificado no `c4` em 2026-11-10 (`create --schema-version 3.0` →
> `set --rules` → `1.0`). Em automação, sempre passe a versão explicitamente; o playbook
> `configure-openstack-oidc.yml` lê a versão atual com `mapping show` e a repassa no
> `mapping set`.

**Plano de migração** — não aplicar direto:

1. Aplicar o mapping novo **mantendo `1.0`** e deixar todo mundo federado logar uma vez,
   confirmando que cada um ganhou `personal-<username>` com `member`. Em `1.0` o `admin` antigo
   nos projetos pessoais **não** sai sozinho: foi removido à mão em 2026-11-28.
2. Auditar quem tem roles de projeto manuais fora do mapping
   (`openstack role assignment list --names`): no 3.0 esses roles somem no próximo login.
3. Só então `mapping set --schema-version 3.0`.

Referência de impacto no lab (2026-11-10): o único projeto com atribuições manuais é
`openstack-project` (vazio: 0 servers/volumes/networks), com `admin` para `zematheus` e
`nicolas`, e `reader` para `nicolas`, `leopissolati`, `n-qber`. O `system all` do
`zematheus` permanece.

### 6.7. Login via CLI (`openstack`)

O caminho de CLI já está montado no `keystone_httpd`. O Apache tem um *resource server* OIDC
para o endpoint federado:

```apache
OIDCOAuthVerifyJwksUri https://cumulus.dc.ufscar.br:8443/realms/cloudlabs/protocol/openid-connect/certs

<LocationMatch /v3/OS-FEDERATION/identity_providers/keycloak/protocols/openid/auth>
    Require valid-user
    AuthType auth-openidc
</LocationMatch>
```

Ou seja: o `openstack` manda `Authorization: Bearer <access_token>` do Keycloak, o Apache
valida a assinatura contra o JWKS do realm, injeta as claims com prefixo `OIDC-`
(`OIDCClaimPrefix "OIDC-"`) e o Keystone aplica o `keycloak_mapping` normalmente.

**Fluxo recomendado — device authorization** com o client público `openstack-cli` (sem segredo):

```bash
export OS_AUTH_URL=http://eno3.c4.os:5000/v3
export OS_AUTH_TYPE=v3oidcdeviceauthz
export OS_IDENTITY_PROVIDER=keycloak
export OS_PROTOCOL=openid
export OS_CLIENT_ID=openstack-cli
export OS_CODE_CHALLENGE_METHOD=S256
export OS_SCOPE="openid profile email"
export OS_DISCOVERY_ENDPOINT=https://cumulus.dc.ufscar.br:8443/realms/cloudlabs/.well-known/openid-configuration
export OS_PROJECT_NAME=personal-<usuario> OS_PROJECT_DOMAIN_NAME=default

openstack token issue          # imprime URL + código; abra, entre pelo GitHub
```

O plugin `v3oidcdeviceauthz` existe no `keystoneauth1` 5.17.0 instalado no `c4`
(`/opt/openstack-cli`): ele só manda `client_secret` se houver um, e suporta PKCE
(`code_challenge_method` `S256`). O Apache aceita o access token de qualquer client do realm
(valida só a assinatura pelo JWKS), então o `openstack-cli` funciona sem mudança no `keystone_httpd`.
O `client_secret` do `openstack-auth` **não** deve ser distribuído para usuários.

O device grant é por client (`oauth2.device.authorization.grant.enabled`), não há toggle de realm.

**Alternativas**

- `OS_AUTH_TYPE=v3oidcpassword` + `OS_USERNAME`/`OS_PASSWORD`: usa o `openstack-auth`
  (`directAccessGrantsEnabled: true`), então exige o `client_secret`. Só para operadores, e só
  para quem tem **senha local** no Keycloak.
- Token obtido fora (curl/device) + `OS_AUTH_TYPE=v3oidcaccesstoken` +
  `OS_ACCESS_TOKEN=<jwt>` — bom para script/debug.

**Depois do login**

- O token vem **sem escopo**. Para escopar direto na CLI:
  `export OS_PROJECT_NAME=personal-<usuario> OS_PROJECT_DOMAIN_NAME=default`.
  Validado em 2026-11-10 (ainda com `admin` no projeto pessoal): `openstack token issue` com device code devolveu
  `project: personal-n-qber`, `roles: [admin, member, manager, reader]`,
  `user.OS-FEDERATION.groups: [8f25a5a2…]` (grupo `cloudlabs-managers`) e catálogo com 6 serviços;
  `GET /v3/users` com esse token responde **200**. Com `member` no projeto pessoal, um
  usuário **fora** de `/cloudlabs-managers` deve receber 403 nessa chamada.
- **`--os-system-scope all` não funciona para token federado** (HTTP 500 no Keystone —
  não há payload class para federado+system). E role em `system all` **não** entra em token
  project-scoped. Por isso o grupo `cloudlabs-managers` tem `admin` no projeto `admin`: managers
  escopam o token em `OS_PROJECT_NAME=admin` para tarefas de cloud admin (o `admin` de projeto vale
  como global neste deployment, §6.1). A validação de 2026-11-10 com `GET /v3/users` → 200 só
  funcionou porque o token tinha `admin` direto no projeto pessoal, não por causa do `system all`.
- **NixOS/notebook**: `nix-shell -p openstackclient` já traz `keystoneauth1` com
  `v3oidcdeviceauthz`. Se `cumulus.dc.ufscar.br` travar no IPv6 (o AAAA da UFSCar não
  responde e o `requests` não faz Happy Eyeballs), force IPv4 com
  `echo '200.18.99.87 cumulus.dc.ufscar.br' | sudo tee -a /etc/hosts`.
- Para inspecionar o resultado sem CLI: `GET /v3/auth/tokens` com `X-Subject-Token: <token>` —
  os grupos ficam em **`token.user["OS-FEDERATION"]["groups"]`** (lista de IDs), não em
  `token.user["OS-FEDERATION:groups"]`.

---

## 7. Metadados do Apache `mod_auth_openidc`

O módulo Apache `mod_auth_openidc` no nó controlador `c4` consome arquivos de metadados no diretório `/etc/kolla/keystone-httpd/federation/oidc/metadata/`:

### Arquivos Gerados:
1. **`*.client`** (Permissão `0660 root:root`):
   ```json
   {"client_id": "openstack-auth", "client_secret": "<RESOLVIDO_DO_OPENBAO>"}
   ```
2. **`*.conf`** (Permissão `0660 root:root`):
   ```json
   {}
   ```
3. **`*.provider`** (Permissão `0660 root:root`):
   JSON completo retornado por `curl -sS https://cumulus.dc.ufscar.br:8443/realms/cloudlabs/.well-known/openid-configuration`.

### Variantes de Nomeação de Arquivo Suportadas:
Para garantir total compatibilidade com variações de parsing da biblioteca Apache:
* `cumulus.dc.ufscar.br:8443%2Frealms%2Fcloudlabs.*`
* `cumulus.dc.ufscar.br%3A8443%2Frealms%2Fcloudlabs.*`
* `https%3A%2F%2Fcumulus.dc.ufscar.br%3A8443%2Frealms%2Fcloudlabs.*`

---

## 8. Automação Ansible: Guia Passo a Passo

O provisionamento completo é executado de forma 100% idempotente através do playbook:
[`scripts/configure-openstack/configure-openstack-oidc.yml`](../../scripts/configure-openstack/configure-openstack-oidc.yml).

### Execução no Nó `os-deploy-helper`:
```bash
cd ~/ansible-scripts/configure-openstack

OPENBAO_TOKEN="<SEU_TOKEN>" ansible-playbook \
  -i /home/ubuntu/deploy-openstack-metal/inventory/multinode.generated \
  -e target_hosts=c4 \
  configure-openstack-oidc.yml
```

### Validação de Idempotência:
Execuções repetidas confirmam que o estado do sistema permanece íntegro e sem mutações desnecessárias:
```text
PLAY RECAP *************************************************************************************************
c4                         : ok=15   changed=0    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0
```

---

## 9. Procedimento para Rotação de Segredos

Caso seja necessário rotacionar o segredo do OpenStack:

1. **Gerar novo segredo no Keycloak**:
   - Acesse o Console de Administração do Keycloak ➔ Realm `cloudlabs` ➔ Clients ➔ `openstack-auth` ➔ Credentials ➔ **Regenerate Secret**.
2. **Atualizar no OpenBao**:
   ```bash
   # no nó líder do cofre, com um token que possa escrever em secret/iam/openstack
   bao kv patch secret/iam/openstack client_secret=-   # lê o valor do stdin, não fica no histórico do shell
   ```
3. **Executar o Playbook Ansible**:
   ```bash
   ansible-playbook -i inventory/multinode.generated -e target_hosts=c4 configure-openstack-oidc.yml
   ```
4. O playbook atualizará os arquivos `.client` no nó `c4` e reiniciará o container `keystone_httpd`. O Horizon passará a autenticar imediatamente com o novo segredo sem downtime para os demais serviços.

---

## 10. Acesso Remoto via Túnel SOCKS5 (Sem VPN)

> Com o evento aberto, a equipe também entra pelo caminho público
> (`https://cumulus.dc.ufscar.br/`, opção "Keycloak SSO"). Testado até a tela de login do
> realm `cloudlabs`, com `redirect_uri` aceito. Ver
> [convidados-e-acesso-publico.md](convidados-e-acesso-publico.md). Fora de evento, use a
> VPN ou o túnel abaixo.

Para operadores fora da rede local:

1. **Abrir túnel SOCKS5 via SSH**:
   ```bash
   ssh -D 1080 -N -p 2002 nicolas@nimbus.dc.ufscar.br
   ```
2. **Abrir navegador direcionado ao SOCKS5**:
   ```bash
   google-chrome --user-data-dir=/tmp/openstack-chrome --proxy-server="socks5://127.0.0.1:1080" http://eno3.c4.os/
   ```
   *(No Firefox: Configurações de Rede ➔ Manual ➔ Host SOCKS: `127.0.0.1`, Porta: `1080`, SOCKS v5, marcar "Proxy DNS when using SOCKS v5").*

---

## 11. Lições Aprendidas & Solução de Problemas

1. **Formato das Chaves de Mapeamento no uWSGI**:
   * Ao repassar a requisição autenticada do Apache para o Keystone via socket uWSGI, as variáveis de claim do OIDC chegam no WSGI environment com o prefixo literal configurado no Apache (`OIDC-preferred_username`), e não no formato de cabeçalho HTTP clássico (`HTTP_OIDC_*`). O arquivo de regras deve contemplar explicitamente as chaves `OIDC-*`.
   * **Somente claims string chegam.** O `mod_auth_openidc` descarta claims multi-valorados (arrays): `groups`, `realm_access`, `aud` etc. não aparecem no environment em **nenhuma** variante de nome (`OIDC-groups`, `OIDC-GROUPS`, `OIDC_CLAIM_groups`, `HTTP_OIDC_CLAIM_GROUPS` — todas testadas). Se uma decisão de RBAC depende de lista, exponha-a como claim string (ver `cloudlabs_role`).
2. **Onde os grupos aparecem no token do Keystone**:
   * No JSON de `GET /v3/auth/tokens`, os grupos federados ficam em `token.user["OS-FEDERATION"]["groups"]` (lista de `{"id": ...}`) — **não** em `token.user["OS-FEDERATION:groups"]`. Ler a chave errada dá a impressão falsa de que o mapping não aplicou.
3. **Memberships de grupo federado são "expiráveis"**:
   * O Keystone grava os grupos do mapping em `ExpiringUserGroupMembership`
     (`keystone/identity/shadow_backends/sql.py::add_user_to_group_expires`), com TTL renovado a
     cada login e limpeza automática do que sumiu do mapping
     (`cleanup_stale_group_memberships`). Por isso `openstack group contains user
     cloudlabs-managers <user>` responde **`not in group`** mesmo com tudo funcionando — a
     consulta olha a tabela de memberships "normais".
4. **Token federado não aceita `system` scope**:
   * `keystone/token/providers/fernet/core.py::_determine_payload_class_from_token` não tem branch
     para federado + `system_scoped` → retorna `None` e o `create_token` estoura (HTTP **500**
     HTML, não JSON). Consequência prática: usuário federado **nunca** obtém token
     system-scoped; `--os-system-scope all` sempre falha. Role em `system all` também não aparece
     em token project-scoped, então para federado ela não serve para nada. O cloud admin dos
     managers vem do `admin` do grupo `cloudlabs-managers` no projeto `admin`.
5. **Autorização que vazava para todo mundo (corrigido em 2026-11-28)**:
   * `admin` no projeto pessoal valia como cloud admin (ver §6.1), e os IdP mappers hardcoded do GitHub punham todo login em `/cloudlabs-managers` (ver §4). Resultado: qualquer membro da org que logasse virava cloud admin.
   * Correção: `member` no projeto pessoal, atributo de grupo no lugar dos mappers, remoção manual do `admin` que já tinha sido dado e do grant direto por usuário (o antigo `ensure-openstack-admin-access.yml`).
   * O `trusted_dashboard` do Horizon (`[federation]` no `keystone.conf`) é configuração do Kolla: vive no `deploy-openstack-metal` (overrides do `keystone.conf`), não em playbook deste repositório. Editar o arquivo à mão em `/etc/kolla` some no próximo `kolla-ansible reconfigure`.
6. **Permissões de Certificado no HAProxy do IdP**:
   * O certificado `/etc/ssl/private/haproxy/haproxy.pem` na VM `idp` estava com permissão `0600` pertencente a `root:root`. O container unprivileged do HAProxy não conseguia iniciar. Corrigido com `chmod 0644`.
7. **Purga de Histórico no `deploy-openstack-metal`**:
   * O arquivo `.client` contendo credenciais antigas foi completamente eliminado do histórico Git usando `git-filter-repo --replace-text` em todas as branches (`deploy-secomp` e `fix-ovn-bug`).
   * Aos demais desenvolvedores com clones existentes, basta sincronizar com:
     ```bash
     git fetch origin
     git reset --hard origin/<sua-branch>
     ```
