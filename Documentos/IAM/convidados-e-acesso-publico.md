# Convidados de evento e acesso público ao OpenStack (liga/desliga)

> Estado em 2026-12-03: **no ar, em teste**, pelo nome provisório `https://cumulus.dc.ufscar.br/`
> (porta 443). O nome definitivo do Horizon público será `https://cloudlabs.dc.ufscar.br/`
> (pedido à SIn, ver [§8](#8-trocar-cumulus-por-cloudlabs)). O login (Keycloak) continua em
> `https://cumulus.dc.ufscar.br:8443`.
>
> A config do kolla que era feita à mão foi portada para o `deploy-openstack-metal` e aplicada
> em 03/12 ([§9](#9-config-do-kolla-no-deploy-openstack-metal)).
> Ver também: [política de limites](politica-de-limites.md) · [plano de testes](plano-de-testes-convidados.md) · [reiniciar serviços](reiniciar-servicos.md).

## 1. O que é

Dois problemas de partida:

- **A VPN fica fora do esquema de auth.** O OpenStack só era alcançável pela VPN
  WireGuard da nimbus, com peers criados à mão. Alunos de fora do projeto não têm como
  entrar sem alguém da equipe gerar um peer.
- **Gente de fora em eventos.** A ideia é receber alunos da UFSCar em eventos como a
  SECOMP, com recursos limitados e sem dar VPN para ninguém.

A solução tem quatro peças:

- **Só navegador.** Convidados usam Horizon e console noVNC, por um nome público na 443.
- **Login com conta institucional.** Qualquer conta Google Workspace da UFSCar
  (`@estudante.ufscar.br`, alunos, ou `@ufscar.br`, professores e servidores) entra, num realm separado do Keycloak (`convidados`).
- **Projeto e quota automáticos.** Cada convidado ganha um projeto próprio no domínio
  `convidados` com quota pequena: 1 VM, 2 vCPU, 4 GB de RAM, 20 GB de disco e nenhum
  IP público.
- **Liga/desliga.** Fora do evento, o Horizon e o Keystone públicos dão 403 e o realm
  fica desligado. Um comando abre e fecha.

A equipe **não muda nada**: continua no `http://eno3.c4.os` pela VPN. A única diferença
é que o console das VMs passou a abrir pela URL pública
(`https://cumulus.dc.ufscar.br/vnc_lite.html?...`), porque o Nova só tem um
`novncproxy_base_url`.

## 2. Desenho

```mermaid
flowchart LR
    subgraph Internet
        B[Navegador do convidado]
    end
    subgraph idp.maas ["idp.maas (200.18.99.87)"]
        H443["HAProxy :443<br/>frontend openstack_publico<br/>flag evento.map"]
        H8443["HAProxy :8443"] --> KC["Keycloak<br/>realms cloudlabs + convidados"]
    end
    subgraph c4 ["c4 (192.168.200.254)"]
        HZ["Horizon :80"]
        KS["keystone_httpd :5000<br/>mod_auth_openidc"]
        VNC["nova-novncproxy :6080"]
        REC["guest-reconciler<br/>(timer 20 s)"]
    end
    B -->|"/ (resto)"| H443 --> HZ
    B -->|"/v3/auth/OS-FEDERATION/.../websso<br/>/redirect_uri"| H443 --> KS
    B -->|"/vnc_lite.html, /core/, /vendor/, /app/<br/>websocket ?token="| H443 --> VNC
    B -->|login| H8443
    REC -->|"quota, RBAC evento-net, member"| KS
```

### 2.1 Um nome só, roteado por caminho

O HAProxy do idp.maas (`files/haproxy.cfg`, frontend `openstack_publico`) escuta na 443
do host (4443 dentro do container) e usa o mesmo certificado do Keycloak.

| Caminho | Vai para | Observação |
|---|---|---|
| `/v3/auth/OS-FEDERATION/identity_providers/keycloak-convidados/protocols/openid/websso` | Keystone `c4:5000` | só o WebSSO dos convidados. O resto de `/v3` e `/v2.0` leva **403**, ou seja, a API do Keystone não fica pública. O WebSSO da equipe (`keycloak`) e o genérico (`websso/openid`) também levam 403 desde 03/12: equipe só pela VPN |
| `/redirect_uri` | Keystone `c4:5000` | callback do `mod_auth_openidc` |
| `/vnc_lite.html`, `/core/`, `/vendor/`, `/app/`, e websocket (`Upgrade: websocket` + `?token=`) | noVNC `c4:6080` | **passa mesmo com o evento fechado** (ver §6) |
| `/evento` | redirect 302 | link curto do evento (QR code): leva direto ao login de convidado e grava o cookie `evento_fase` (ver §2.3) |
| `/evento/aguarde` | página estática do próprio HAProxy | página de espera do 1º acesso (`haproxy-flags/evento-aguarde.html`) |
| `/evento/admitir` | `guest-admit` `c4:8099` | gatilho do reconciler: só `POST`, só com sessão do Horizon, 5/min por sessão e 120/min por IP |
| resto | Horizon público `horizon-pub:80` (c4:80 de reserva) | o `Location: http://eno3.c4.os:5000/...` que o Horizon manda vira `https://<nome>/...` |

Também no frontend público: **o POST de login do Horizon só passa com a escolha de SSO**
(corpo urlencoded pequeno, um único `auth_type` de SSO, sem `password`); o resto leva 403. O
login por senha local do Keystone ("Keystone Credentials") só funciona pela VPN, o que
evita brute force nas contas locais pela internet.

No 8443 (Keycloak), o realm `convidados` não aceita de fora o POST do formulário de senha
nem o account console.

Por que um nome só, e não `stratus`, `stratus-console` e `stratus-id`: da internet só
passam 80, 443, 8443 e 8444 até o idp.maas (5000, 6080 e 9443 são filtradas na borda).
Um nome também significa um certificado e um pedido à SIn.

### 2.2 Como o mesmo Keystone serve a VPN e o nome público

O kolla gera tudo apontando para `eno3.c4.os`. Para o mesmo `keystone_httpd` atender os
dois nomes, foram feitas três mudanças:

- `OIDCRedirectURI /redirect_uri`, **relativo**. O `mod_auth_openidc` monta a URL a partir
  do pedido.
- `OIDCXForwardedHeaders X-Forwarded-Host X-Forwarded-Proto`. O HAProxy manda os dois
  headers, então pelo caminho público a URL vira `https://cumulus.dc.ufscar.br/redirect_uri`.
  Pela VPN não vem header nenhum e continua `http://eno3.c4.os:5000/redirect_uri`.
- `OIDCDiscoverURL /redirect_uri?iss=...`, também relativo.

> **Não** pôr `X-Forwarded-Port` no `OIDCXForwardedHeaders`: com ele o `mod_auth_openidc`
> 2.4.15 escreve a porta mesmo quando é a padrão (`https://cumulus.dc.ufscar.br:443/redirect_uri`),
> e o Keycloak recusa com 400 porque esse `redirect_uri` não está cadastrado.

O Horizon ganhou `SECURE_PROXY_SSL_HEADER`, `USE_X_FORWARDED_HOST` e `CSRF_TRUSTED_ORIGINS`.
Assim o `origin` do WebSSO sai `https://<nome>/auth/websso/`, e esse endereço está no
`trusted_dashboard` do Keystone.

### 2.3 Fluxo do convidado

1. O convidado abre `https://<nome>/evento`, ou o Horizon público e escolhe
   **"Convidados UFSCar"**.
2. Keystone → `mod_auth_openidc` → Keycloak, realm `convidados`, client
   `openstack-convidados` (implicit, `id_token`). O browser flow do realm
   (`convidados-browser`) pula a tela do Keycloak: com sessão, volta direto; sem sessão, vai
   direto ao Google com `hd=estudante.ufscar.br,ufscar.br`. Não existe formulário de senha.
3. O Keystone aplica o mapping `convidados_mapping`
   ([`scripts/configure-openstack/files/convidados-mapping.json`](../../scripts/configure-openstack/files/convidados-mapping.json),
   **schema 1.0**). Ele cria o usuário federado `<email>` e o projeto `<email>` no
   domínio `convidados`, com a role **`reader`**. O e-mail precisa casar com
   `^[^@]+@estudante\.ufscar\.br$` ou `^[^@]+@ufscar\.br$`; senão o login é recusado. Essa trava vale mesmo que o
   Keycloak deixe passar.
4. O **guest-reconciler** (no c4; timer de 20 s, ou na hora pelo gatilho do passo 5) acha o
   projeto sem a tag `admitido`. Se a admissão estiver aberta, ele faz, nesta ordem:
   1. aplica a quota de convidado;
   2. compartilha a `evento-net` com o projeto (RBAC `access_as_shared`);
   3. fecha o SG `default` do projeto: tira toda regra de entrada sem origem restrita e
      deixa só entrada do próprio grupo e saída livre;
   4. põe o dono nos grupos das turmas que listam o e-mail dele ([§4.1](#41-turmas-projeto-compartilhado));
   5. dá **`member`** ao dono;
   6. põe a tag `admitido`.

   O `member` só vem depois da quota, então **nunca existe janela com a quota padrão** do
   projeto (10 VMs, 1000 GB, 50 floating IPs).
5. **Página de espera (1º acesso pelo `/evento`).** O Horizon guarda as roles do login, e no
   primeiro login o aluno ainda só tem `reader`. Para ele não cair num Horizon sem *Launch
   Instance*:
   1. o `/evento` grava o cookie `evento_fase=1` (15 min);
   2. no fim do login (302 do `POST /auth/websso/`), o HAProxy troca o destino por
      `/evento/aguarde` e apaga o cookie;
   3. a página faz `POST /evento/admitir`: o `guest-admit` (c4, `192.168.200.254:8099`, só
      aceita o idp.maas) roda o reconciler uma vez e responde 204 (~2 s);
   4. a página refaz o WebSSO. Keycloak e Google já têm sessão, então é silencioso, e o token
      já vem com `member`. O cookie `evento_ok` (30 dias) faz os próximos acessos pularem a
      espera.

   Se o gatilho falhar, a página espera 25 s (o timer resolve) e segue igual. Pedidos
   simultâneos dividem a mesma execução do reconciler, e o `flock` impede o timer e o
   gatilho de rodarem juntos. Quem entra pela opção do Horizon, sem o `/evento`, não passa
   pela espera: se o *Launch Instance* não aparecer, **sair e entrar de novo**.

Por que schema **1.0** fixo: em 1.0 o login só *acrescenta* o `reader`. Em 3.0 o mapping
vira autoritativo e tiraria, a cada login, o `member` que o reconciler deu.

## 3. Peças e onde vivem

| Peça | Onde | Versionado em |
|---|---|---|
| Realm `convidados`: `bruteForceProtected`, sem cadastro, sessão máx. 10h, IdP Google com `hostedDomain` e `syncMode=FORCE`, first-broker-login só com `idp-create-user-if-unique`, browser flow `convidados-browser` (só Google), e-mail/username só o admin edita | Keycloak (idp.maas) | [`roles/deploy/files/schema-convidados.json`](../../scripts/ansible-iam/roles/deploy/files/schema-convidados.json) (só num banco novo) + [`guest-realm.yml`](../../scripts/configure-openstack/guest-realm.yml) (realm existente, idempotente) |
| Client `openstack-convidados` (secret no OpenBao `secret/iam/openstack-convidados`) | Keycloak | idem, `${env.OPENSTACK_CONVIDADOS_CLIENT_SECRET}` |
| `redirectUris` públicos no `openstack-auth` (equipe pelo caminho público; sem uso desde 03/12: o HAProxy barra o WebSSO da equipe no público. Podem sair do client) | Keycloak, realm cloudlabs | [`schema-keycloak.json`](../../scripts/ansible-iam/roles/deploy/files/schema-keycloak.json) |
| Frontend 443, flag `haproxy-flags/evento.map` | HAProxy (idp.maas `/opt/iam`) | [`files/haproxy.cfg`](../../scripts/ansible-iam/roles/deploy/files/haproxy.cfg), [`docker-compose.yml.j2`](../../scripts/ansible-iam/roles/deploy/templates/docker-compose.yml.j2), [`copy-archives.yml`](../../scripts/ansible-iam/roles/deploy/tasks/copy-archives.yml) |
| Domínio `convidados`, IdP `keycloak-convidados`, mapping `convidados_mapping`, protocolo `openid` | Keystone | [`configure-openstack-oidc.yml`](../../scripts/configure-openstack/configure-openstack-oidc.yml) §4 |
| Metadata `.client/.conf/.provider` do issuer `…/realms/convidados` | c4 `/etc/kolla/keystone-httpd/federation/oidc/metadata` | idem |
| `evento-net` (`10.77.0.0/22`, DNS 8.8.8.8/1.1.1.1), `evento-sub`, `evento-router` (gateway em `ext`/`external-gw`, SNAT); quota `rbac_policies=1000` no projeto admin | Neutron | idem |
| `guest-reconciler.py` + `.service`/`.timer`, `guest-quota.json`, flag `/var/lib/guest-reconciler/evento` | c4 | idem + [`files/`](../../scripts/configure-openstack/files/) |
| `guest-cleanup.py` (encerrar evento ou tirar um aluno com `--projeto`) | c4 `/usr/local/sbin` | idem |
| `guest-admit.py` + `.service` (gatilho do reconciler, `:8099`) e `/etc/guest-reconciler/guest-admit.env` | c4 | idem |
| Turmas: `guest-team.py`, projetos e grupos `turma-<nome>`, lista de membros `/var/lib/guest-reconciler/turmas.json` (0600, tem e-mail de aluno) | c4 + Keystone | `guest-team.py` instalado pelo `configure-openstack-oidc.yml`; turma criada pelo [`guest-team.yml`](../../scripts/configure-openstack/guest-team.yml). A lista **não** vai pro repo |
| Página de espera `evento-aguarde.html` | idp.maas `/opt/iam/haproxy-flags/` | [`files/evento-aguarde.html`](../../scripts/ansible-iam/roles/deploy/files/evento-aguarde.html), [`copy-archives.yml`](../../scripts/ansible-iam/roles/deploy/tasks/copy-archives.yml) |
| Horizon público `horizon-pub` (VM do MAAS, fora do c4 e do kolla), backend padrão `horizon_pub_back` com o c4 de reserva (desde 03/12). Só login de convidado: a equipe entra pela VPN | VM `horizon-pub.maas` + HAProxy | [`scripts/horizon-publico`](../../scripts/horizon-publico/), análise em [`analise-horizon-duplo-e-lb.md`](analise-horizon-duplo-e-lb.md) |
| Liga/desliga e encerramento | idp.maas + c4 | [`guest-event.yml`](../../scripts/configure-openstack/guest-event.yml) + [`inventory-evento.ini`](../../scripts/configure-openstack/inventory-evento.ini) |
| Config do kolla (IdP e mapping do Keystone, httpd do Keystone, `trusted_dashboard`, Horizon, policy do Glance, `novncproxy_base_url`) | c4, c5, c6 | `deploy-openstack-metal` (privado), ver [§9](#9-config-do-kolla-no-deploy-openstack-metal) |

### 3.1 Quota de convidado ([`guest-quota.json`](../../scripts/configure-openstack/files/guest-quota.json))

| Recurso | Limite |
|---|---|
| instances / cores / ram | 1 / 2 / 4096 MB |
| volumes / gigabytes / per_volume_gigabytes | 1 / 20 / 20 |
| snapshots / backups | 0 / 0 |
| floating IPs / networks / subnets / routers / subnet pools | 0 |
| ports | 3 |
| security groups / rules | 3 / 30 |
| RBAC policies | 0 |
| load balancers (Octavia) | 0 |
| server groups | 0 |

As flavors que cabem na quota (por exemplo `m1.medium` 2 vCPU/4 GB/20 GB e `m1.small`)
têm no máximo 20 GB de disco local, então "1 VM e 20 GB" vale também sem volume.

O volume, quando existe, vai pro tipo `ceph-rbd` (tipo padrão do projeto); os tipos LVM têm
quota 0. Como mudar e o que mais dá pra limitar: [politica-de-limites.md](politica-de-limites.md).

## 4. Runbook

Tudo roda da **nimbus** (que tem `ansible-playbook` e SSH `ubuntu@` para o idp.maas e o
c4), com um token `iam-reader` curto do OpenBao:

```bash
ssh nimbus
cd <checkout do Auth-repo>/scripts/configure-openstack
export OPENBAO_TOKEN=$(ssh -n ubuntu@vault.maas 'sudo sh -c "BAO_ADDR=http://127.0.0.1:8200 BAO_TOKEN=\$(cat /var/lib/openbao/data/root.token) bao token create -policy=iam-reader -ttl=1h -field=token"')
```

| Ação | Comando | Efeito |
|---|---|---|
| **Abrir** o evento | `ansible-playbook -i inventory-evento.ini guest-event.yml -e evento=aberto` | flag `aberto`, reload do HAProxy, realm ligado, admissão aberta |
| **Fechar** (pausa, entre dias do evento) | `... -e evento=fechado` | Horizon/Keystone públicos: 403. Realm desligado, ninguém novo é admitido. **VMs e projetos ficam.** |
| **Encerrar** | `... -e evento=encerrar` | fecha e **apaga tudo** dos convidados: VMs, volumes, imagens, portas, SGs, RBAC, quotas, projetos (inclusive as turmas), grupos das turmas, a lista de membros, usuários do domínio e do realm. Ficam `evento-net`, router, domínio e realm. |

Antes de encerrar, dá para ver o que vai ser apagado sem apagar nada (no c4):

```bash
ssh nimbus 'ssh ubuntu@c4.os "source admin-openrc.sh && python3 /usr/local/sbin/guest-cleanup.py"'
```

Durante o evento:

- **Divulgar** `https://<nome>/evento` (QR code). Avisar: "entre com sua conta
  @estudante e espere a tela de preparo; se mesmo assim não aparecer *Launch Instance*,
  saia e entre de novo". Manual pro aluno: [manual-do-estudante.md](manual-do-estudante.md).
- **Quem já foi admitido:** `openstack project list --domain convidados --tags admitido`.
- **Log do reconciler:** `journalctl -u guest-reconciler.service -f` (no c4).
- **Tirar um convidado:** no c4, `python3 /usr/local/sbin/guest-cleanup.py --projeto <email>`
  (lista) e depois com `--confirmar` (apaga VM, volume, projeto e usuário). Apagar ou
  desligar também o usuário no realm `convidados`, senão ele entra de novo e ganha um
  projeto novo.
- **Realm:** depois de recriar o Keycloak (ou se alguém mexer no realm pelo console),
  rodar `ansible-playbook -i inventory-evento.ini guest-realm.yml`.

### 4.1 Turmas (projeto compartilhado)

Uma turma é um projeto a mais, `turma-<nome>`, onde um grupo de convidados trabalha junto.
Cada aluno continua com o próprio projeto e troca de projeto pelo seletor do topo do
Horizon.

```bash
# na nimbus; turma.json fica FORA do repo (tem e-mail de aluno)
cat > /tmp/turma.json <<'J'
{"turma": "redes-a", "vagas": 5,
 "membros": ["fulano@estudante.ufscar.br", "ciclana@ufscar.br"], "remover": []}
J
ansible-playbook -i inventory-evento.ini guest-team.yml -e @/tmp/turma.json && rm /tmp/turma.json
```

O [`guest-team.py`](../../scripts/configure-openstack/files/guest-team.py) faz, na mesma
ordem segura do reconciler (role por último):

1. cria o projeto `turma-<nome>` com as tags `turma` e `admitido` (o reconciler não mexe nele);
2. quota = a de convidado × `vagas`, só em VMs, vCPU, RAM, volumes, GB e portas (o que é 0
   continua 0: sem floating IP, rede, router, snapshot, LB); compartilha a `evento-net` e
   fecha o SG `default`;
3. cria o grupo `turma-<nome>` no domínio `convidados` e põe nele quem já entrou alguma vez;
4. dá `member` ao grupo no projeto;
5. grava a lista no c4. Quem ainda não entrou vai pro grupo **na admissão**, pelo reconciler.

Rodar de novo é seguro (idempotente). A lista só cresce: para tirar alguém, `"remover"`.
Quem já está no Horizon só vê a turma depois de **sair e entrar** (as roles e a lista de
projetos ficam no login). No login, o Horizon pode abrir direto na turma; o seletor troca.
Apagar uma turma: no c4, `guest-cleanup.py --projeto turma-<nome>` (lista) e depois com
`--confirmar` (VMs, volumes, projeto, grupo e a entrada da lista).

**Por que grupo do Keystone e não grupo do Keycloak.** O plano era o padrão do realm
`cloudlabs`: grupo no Keycloak → claim → regra no mapping → grupo Keystone. Não serve aqui:
o usuário do aluno só existe no Keycloak depois do 1º login (o professor não consegue
montar a turma antes da aula), e o `mod_auth_openidc` descarta claims em lista, então cada
aluno caberia em uma turma só. Grupo persistente no Keystone mais a lista no c4 resolvem os
dois, sem mexer no realm nem no mapping. O mapping continua em schema 1.0 (só acrescenta),
então o login não tira o aluno do grupo.

Testado em 03/12 com a `turma-teste` (2 vagas, conta de aluno do dono do IAM): a turma
aparece no seletor depois de entrar pelo `/evento`, com *Disparar Instância* liberado e a
quota de 2 VMs; o reconciler põe no grupo quem está na lista; `remover` tira; entrada
inválida (domínio fora do mapping, nome com maiúscula, `vagas` > 30) é recusada.

## 5. Login Google (`@estudante.ufscar.br` e `@ufscar.br`)

O Google está ligado desde 28/11. O realm não tem usuário local: o de teste foi apagado
em 03/12 (o `secret/iam/convidados-teste` pode sair do OpenBao). Para recriar o Google do zero:

1. **OAuth client no Google Cloud**, num projeto GCP:
   - tela de consentimento "External" com os escopos básicos (`openid email profile`).
     "Internal" só serve se `estudante.ufscar.br` e `ufscar.br` forem a mesma organização
     do Workspace (fale com a SIn): com "Internal", conta da outra organização leva
     `Error 403: org_internal` do Google;
   - credencial "OAuth client ID" do tipo **Web application**;
   - Authorized redirect URI: `https://cumulus.dc.ufscar.br:8443/realms/convidados/broker/google/endpoint`.
2. **Gravar no OpenBao.** O segredo vai pelo stdin:
   `bao kv put secret/iam/google client_id=<id> client_secret=-`.
3. **Criar o IdP `google` no realm** com kcadm, na forma de `identityProviders[0]` do
   `schema-convidados.json`:
   - `hostedDomain=estudante.ufscar.br,ufscar.br` (lista separada por vírgula; o Keycloak
     confere o claim `hd` contra ela; o `guest-realm.yml` mantém o valor);
   - `firstBrokerLoginFlowAlias=convidados-first-broker-login`, que só cria a conta, sem
     vincular a contas existentes;
   - `trustEmail=true`;
   - `syncMode=FORCE` (nome e e-mail voltam do Google a cada login).
4. **Só Google, sem tela do Keycloak:** rodar `guest-realm.yml`. Ele cria o browser flow
   `convidados-browser` (cookie ou *Identity Provider Redirector* pro `google`), deixa
   e-mail e username editáveis só pelo admin e tira o `manage-account` das default roles.
   O Keystone identifica o aluno pelo e-mail, então ele tem que ser sempre o do Google.
5. **Testar** com uma conta `@estudante`, uma `@ufscar.br` e uma Gmail pessoal (tem que ser
   recusada).

Pra mudar os domínios aceitos, trocar nos três lugares juntos: `convidados-mapping.json`
(Keystone), `HOSTED_DOMAINS` do `guest-realm.py` e `hostedDomain` do `schema-convidados.json`.

## 6. Segurança: o que fica exposto

| | Evento **aberto** | Evento **fechado** |
|---|---|---|
| Horizon público | sim, com login só por WebSSO (POST de login sem escolha de SSO leva 403) | 403 |
| Keystone público | só `/v3/auth/OS-FEDERATION/.../websso` e `/redirect_uri` | 403 |
| Console noVNC | estático + websocket com token | **igual** |
| Realm `convidados` | ligado, só Google (sem formulário de senha nem account console de fora) | desligado |
| Página de espera / gatilho | `/evento/aguarde`, `/evento/admitir` | 403 |
| Admissão (reconciler) | aberta | fechada |

- **Console sempre aberto.** A página do noVNC é estática. O websocket faz o upgrade até
  com token inválido (101), mas o `nova-novncproxy` valida o token logo depois e derruba
  a conexão: sem um token de uso único, gerado pelo Nova para alguém logado, não sai
  imagem nenhuma. Testado: com token real chega `RFB 003.008`.
- **Rede compartilhada, isolada por SG.** Os convidados dividem a `evento-net` (mesma L2,
  com port security do OVN contra spoofing de IP/MAC). O isolamento entre alunos é o SG
  `default` de cada projeto, que o reconciler fecha na admissão (entrada só do próprio
  grupo): um convidado não alcança a VM do outro. O aluno ainda pode abrir **a própria** VM
  criando regra no SG dele; ver §12. Projetos admitidos antes dessa regra (03/12):
  `guest-reconciler.py --isolar-admitidos`, uma vez.
- **Saída para a internet.** As VMs saem pela internet via SNAT do `evento-router`
  (`100.64.0.0/24` → UFSCar). Isso abre espaço para abuso (spam, mineração) com IP da
  universidade. Se incomodar, dá para tirar o gateway do router, mas aí não tem `apt`.
- **Imagens.** Convidado não cria imagem (upload, snapshot de VM, volume → imagem, import
  por URL): policy do Glance nega `add_image` ao domínio `convidados` desde 03/12. O
  catálogo é o das imagens públicas, curado pela equipe.
- **Corrida na quota.** Duas VMs pedidas ao mesmo tempo podem passar pela API. A
  rechecagem do conductor põe a segunda em ERROR ("Quota exceeded for instances … 1 of 1"),
  então a quota vale, só que de forma assíncrona.
- **Botão "Keystone Credentials".** As contas locais do Keystone são obrigatórias:
  serviços, `admin` e o break-glass com `admin-openrc`. O botão continua no Horizon, mas
  o caminho público bloqueia o POST com senha. Ainda há humanos com senha local
  (`gabriel_a`, `gmsb`, `juliana`, `guest` e usuários SEED): decidir se tiramos o botão
  de vez.

## 7. Verificação feita (2026-11-28)

Do notebook (internet) e da nimbus, pelo caminho público:

- `/` e `/auth/login/`: 200; `/v3/projects`: 403; `/evento`: 302 para o WebSSO de
  convidados.
- Login completo do usuário de teste, sem navegador (script com cookies):
  - `/evento` → Keystone → `mod_auth_openidc` → Keycloak `convidados`, com
    `redirect_uri=https://cumulus.dc.ufscar.br/redirect_uri`;
  - POST do id_token → Keystone `sso_callback` → Horizon `/auth/websso/` → `/project/`,
    com o usuário `teste@estudante.ufscar.br`.
- Projeto criado no domínio `convidados` e admitido no primeiro ciclo do reconciler:
  tag `admitido`, `reader` + `member`.
- Com o token do convidado:
  - floating IP: 409 OverQuota;
  - rede própria: 409 OverQuota;
  - volume de 30 GB: 413;
  - 2ª VM: ERROR por quota (ver §6).
  - Redes visíveis: `evento-net`, `ext` e as duas redes compartilhadas que já existiam
    (`kubernetes-network`, `magnum-nodes`).
- Console: URL `https://cumulus.dc.ufscar.br/vnc_lite.html?...`; websocket com token real
  devolve `RFB 003.008` (c5 e c6).
- Equipe pela VPN, sem regressão:
  - WebSSO `keycloak` em `eno3.c4.os:5000` mantém `redirect_uri=http://eno3.c4.os:5000/redirect_uri`;
  - Horizon `eno3` 200 com as três opções de login;
  - `openstack token issue` ok.
- VM de convidado, com o token dele: `m1-nano`, boot por volume de 5 GB a partir da
  cirros, na `evento-net`. Ficou ACTIVE em 37 s com IP `10.77.0.23`, o console saiu com a
  URL pública, e a VM e o volume foram apagados depois (o `guest-cleanup.py` em modo
  listagem mostra 0 servers e 0 volumes). A primeira tentativa ficou presa em
  `scheduling` enquanto um Rally (`Experimento-Carga`, ~370 VMs) enchia o scheduler.

## 8. Trocar `cumulus` por `cloudlabs`

Quando a SIn criar `cloudlabs.dc.ufscar.br`:

1. **DNS.** Pedir **só o registro A** (`200.18.99.87`), a não ser que o IPv6 chegue de
   fato no idp.maas. O `cumulus` tem AAAA (`2801:b0:30:101::87`), e o IPv6 da UFSCar já
   deu problema; vale testar pelo 4G.
2. **Certificado.** Pôr o novo nome no certbot do idp.maas (a porta 80 precisa estar
   livre na hora):
   `certbot certonly --standalone --expand -d cumulus.dc.ufscar.br -d cloudlabs.dc.ufscar.br`,
   depois o `renew-cert.sh` (que remonta o `.pem` e dá HUP). No Auth-repo,
   `configure-tls.yml` passa a pedir os dois nomes.
3. **O que já está pronto:**
   - os `redirectUris` (`openstack-auth` e `openstack-convidados`);
   - o `trusted_dashboard`;
   - o `CSRF_TRUSTED_ORIGINS`;
   - o HAProxy, que roteia por caminho e não depende do nome.
4. **Console.** `novncproxy_base_url` no c5/c6 passa para
   `https://cloudlabs.dc.ufscar.br/vnc_lite.html`, com restart do `nova_compute`.
5. **Divulgação.** O link do evento passa a ser `https://cloudlabs.dc.ufscar.br/evento`.

## 9. Config do kolla no `deploy-openstack-metal`

Branch `iam/convidados-acesso-publico` do `deploy-openstack-metal` (privado; PR #2, base
`deploy-secomp`). Aplicada em produção em 03/12 a partir do `os-deploy-helper`, só nos
serviços keystone, horizon e glance.

| Arquivo | O que faz |
|---|---|
| `etc/kolla/globals.yml` | IdP `keycloak-convidados` (domínio `convidados`, mapping `convidados_mapping`) em `keystone_identity_providers`/`keystone_identity_mappings` (o kolla **apaga IdP que não está declarado**); `keystone_federation_oidc_forwarded_headers`; `keystone_trusted_dashboards` com os nomes públicos |
| `etc/kolla/config/keystone/httpd-keystone.conf` | override do httpd: `OIDCRedirectURI` e `OIDCDiscoverURL` relativos, `OIDCXForwardedHeaders X-Forwarded-Host X-Forwarded-Proto` e o `<LocationMatch>` do IdP de convidados (§2.2) |
| `etc/kolla/config/keystone/convidados-mapping.json` | o mapping dos convidados (mesmo do Auth-repo) |
| `etc/kolla/config/keystone/oidc-metadata/*convidados*` | `.conf`/`.provider` do issuer de convidados. Os `.client` têm o secret e ficam **fora do git** (só no helper) |
| `etc/kolla/config/keystone/mapping-rules.json` | mapping da equipe igual ao de produção |
| `etc/kolla/config/horizon/_9999-custom-settings.py` | opção "Convidados UFSCar", headers de proxy, `CSRF_TRUSTED_ORIGINS`, `LAUNCH_INSTANCE_DEFAULTS` (VM sem volume por padrão) |
| `etc/kolla/config/glance/policy.yaml`, `etc/kolla/config/horizon/glance_policy.yaml` | `add_image` negado ao domínio `convidados` (na API e nos botões do Horizon) |
| `etc/kolla/config/nova/nova-compute.conf` | `novncproxy_base_url` público. **Ainda não aplicado:** c5/c6 têm o valor à mão desde 28/11; o c4 ainda usa `eno3.c4.os:6080`, então o console de uma VM de convidado que cair no c4 não abre de fora |

Cuidados ao aplicar:

- **O `globals.yml` do helper tem coisas que não estão em branch nenhuma** (CloudKitty, port
  forwarding). Não rodar `01-prepare-kolla.yml` (copia o globals da branch) até o globals real
  ser commitado. Em 03/12 o bloco de convidados foi aplicado à mão no globals do helper e os
  arquivos de `etc/kolla/config` foram copiados um a um.
- Aplicar com `playbooks/04-kolla.yml` limitado às tags dos serviços, sem Rally nem
  experimento rodando (o Keystone fica ~10 s fora).
- Branches antigas do deploy têm um mapping da equipe desatualizado: não fazer deploy do
  keystone a partir delas (ver [openstack-keystone-oidc-federation.md](openstack-keystone-oidc-federation.md) §6.3).

Fora do kolla, versionado aqui no Auth-repo:

- **idp.maas** `/opt/iam`: `haproxy.cfg`, `docker-compose.yml`, `haproxy-flags/evento.map` e
  `haproxy-flags/evento-aguarde.html` (role `deploy`). O OpenFGA foi desligado em 03/12.
- **Keycloak:** realm `convidados` e client `openstack-convidados` (`schema-convidados.json` +
  `guest-realm.yml`); `redirectUris` públicos no `openstack-auth`.
- **OpenBao:** `secret/iam/openstack-convidados`, `secret/iam/google`.
- **Keystone/Neutron:** domínio, IdP, mapping, protocolo, `evento-net`/`evento-sub`/`evento-router`,
  quota `rbac_policies=1000` do projeto admin (`configure-openstack-oidc.yml`).
- **c4:** `guest-reconciler` (timer), `guest-admit`, `guest-cleanup.py`, quota, flag de admissão.

### Rollback

- **Desligar só o acesso público:** `-e evento=fechado`.
- **HAProxy:** cada mudança deixa `/opt/iam/haproxy.cfg.bak-<data>`. Voltar com
  `sudo sh -c 'cat haproxy.cfg.bak-<data> > haproxy.cfg'` e `docker kill -s HUP haproxy`
  (editar no lugar: o arquivo é montado sozinho, ver [reiniciar-servicos.md](reiniciar-servicos.md) §3).
- **Kolla:** voltar os arquivos no helper e reaplicar as mesmas tags.

## 10. Lições do caminho

- **`mod_auth_openidc` responde 401 a quem não parece navegador.** Pedido sem
  `Accept: text/html` leva 401 em vez de redirect. Em teste com script, mandar o
  `Accept`.
- **`X-Forwarded-Port` põe a porta no `redirect_uri`, ver §2.2.**
- **O HAProxy manda `location` em minúsculas.** Cliente que procura o header com case
  exato não acha.
- **`haproxy.cfg` é bind mount de arquivo único.** Editar com `sed -i` cria inode novo e
  o container continua vendo o antigo. Reescrever no lugar (`open(..., "r+")` ou `cat >`)
  e dar HUP. A flag fica num **diretório** montado justamente por isso.
- **Não reiniciar Keystone durante teste de carga.** No restart (≈10 s) o Neutron
  responde 503 e as VMs em criação falham (`Instance failed to spawn: neutronclient
  ServiceUnavailable`). Isso aconteceu com umas 6 VMs do Rally no c5 em 2026-11-28.
- **O Horizon valida o token do WebSSO no Keystone que aparece no `Referer`.** Pelo caminho
  público o `Referer` é `https://cumulus.../v3/...`, e o Horizon chamava
  `https://cumulus.../v3/auth/tokens`, que o HAProxy bloqueia: o login dava "Credenciais
  inválidas" depois do Keycloak aceitar. `WEBSSO_USE_HTTP_REFERER = False` faz o Horizon
  usar sempre o `OPENSTACK_KEYSTONE_URL` interno. O teste por script não mandava `Referer`
  e por isso passava.
- **O formulário do Horizon sempre manda `password=`, mesmo vazio.** A primeira versão da
  regra (`(^|&)password=`) barrou o login SSO de verdade no navegador; o teste por script
  entrava pelo `/evento` e não pegou. A regra certa só casa senha preenchida:
  `(^|&)password=[^&]`.
- **`nova_compute` pode demorar minutos para voltar a `up`.** Com muitas VMs, o c5 levou
  ~5 min no resource tracker; não é falha.

## 11. Depois: VPN da equipe com NetBird

Para a equipe, que hoje usa peers WireGuard feitos à mão:

- **Servidor:** NetBird no idp.maas ou numa VM, com login pelo realm `cloudlabs`. Cada
  um instala o cliente, roda `netbird up` e loga no Keycloak.
- **Acesso por grupo:** rotas e DNS (`.os`/`.maas`) empurrados conforme o grupo do
  Keycloak.
- **Ciclo de vida:** relogin a cada 7 dias. Para tirar alguém, desligar no Keycloak e
  bloquear no NetBird.
- **Pré-requisito:** o routing peer fica na nimbus e precisa de quem tem root lá.
- **Break-glass:** o `wg0` atual continua.

## 12. Pendências da rede dos convidados

Hoje o aluno acessa a VM só pelo console no navegador: a VM não tem IP público e o evento não dá
VPN. Fica pra depois:

- **VPN pro aluno chegar na própria VM.** Recomendação: overlay com login OIDC pelo realm
  `convidados` (NetBird, o mesmo do §11, ou Headscale). O aluno instala o cliente na VM e no
  notebook e entra com a conta UFSCar. A política libera cada usuário só pros próprios
  dispositivos. Assim não precisa de gateway na `evento-net` nem de IP público, e o isolamento
  vem da identidade, não de tabela de IP. PoC antes: confirmar que a ferramenta tem essa
  política "só os próprios dispositivos" pronta e que a VM fecha o túnel saindo pelo SNAT.
  Alternativa sob controle total: um gateway WireGuard na `evento-net`, com um peer por aluno
  gerado pelo reconciler e um firewall que libera só as portas do projeto dele. É mais código
  nosso: chaves, entrega da config atrás do Keycloak, firewall sincronizado com as VMs.
- **Aluno abrindo o próprio SG.** Hoje ele pode criar regra de entrada de qualquer origem e
  expor a própria VM aos colegas. Pra travar: policy do Neutron (no `deploy-openstack-metal`)
  negando `create_security_group_rule` ao domínio `convidados`. O reconciler passaria a pôr
  as regras úteis (por exemplo, SSH vindo da faixa da VPN).
- **Rede própria por aluno: não compensa.** Uma rede por projeto sem router próprio não sai
  pra internet. Com router próprio, cada um gasta um IP da `ext`, e o pool `external-gw` tem
  64. E rede por projeto atrás de um router só continua roteando entre os alunos, então
  quem isola é o SG do mesmo jeito.
