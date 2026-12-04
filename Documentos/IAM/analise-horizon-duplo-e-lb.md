# Dois Horizons e load balancer

> Pergunta: dá pra ter um Horizon só pros convidados, separado do da equipe? E load balancer?
> Resposta curta: **dá, e está no ar**: montado e testado em 03/12/2026 ([`scripts/horizon-publico`](../../scripts/horizon-publico/)),
> padrão do caminho público desde o mesmo dia.
> LB: o HAProxy do idp.maas já faz esse papel. Mais réplicas de Horizon não resolvem o gargalo, que é o c4.

## 1. Como era

- Um Horizon só (kolla, no c4), servindo a VPN (`http://eno3.c4.os`) e o caminho público
  (`https://cumulus…` → HAProxy do idp.maas → `c4:80`).
- O mesmo Horizon mostra pra internet o login por senha (bloqueado no HAProxy, [A2 do relatório]), o login da
  equipe e o dos convidados, e todos os painéis (Magnum, LB, CloudKitty), mesmo os que o aluno não pode usar.
- O host que atende a internet é o controlador: `/etc/kolla` (todas as senhas), MariaDB, RabbitMQ, Keystone.

## 2. Como ficou

```
internet ──443──▶ HAProxy (idp.maas) ──┬─ / ............... horizon-pub:80  (c4:80 de reserva)
                                       ├─ /v3 WebSSO ....... c4:5000
                                       ├─ console .......... c4:6080
                                       └─ /evento/admitir .. c4:8099
VPN ──▶ http://eno3.c4.os ──▶ Horizon do kolla no c4 (sem mudança)
```

- **VM própria** `horizon-pub` (MAAS, host LXD da nimbus; 2 vCPU, 4 GB), **docker compose fora do kolla**, com
  **a mesma imagem** do kolla.
- **Config só de convidado:** login só *Convidados UFSCar*, sem o plugin de senha (nem um POST forjado tenta
  senha); sem painéis de Magnum, LB, CloudKitty e *Acesso à API*; sem botão de upload de imagem; `ALLOWED_HOSTS`
  só com os nomes públicos; cookies só HTTPS; sessão e `SECRET_KEY` próprias. Tabela completa no
  [README](../../scripts/horizon-publico/README.md).
- **Firewall da VM:** entra só o idp.maas na 80 (e a nimbus no SSH); sai só pras APIs do c4 e pro MAAS. A VM não
  fala com a internet. O idp.maas chega pelo NAT da nimbus (`192.168.200.1`), a mesma origem da VPN, então quem
  está na VPN também alcança a VM direto. Como ela não tem login por senha, isso não abre nada além do que o
  Horizon do c4 já mostra pela VPN.
- **HAProxy:** backend novo `horizon_pub_back` com health check da página de login e o Horizon do c4 como
  `backup`: se a VM cair, o c4 assume e o aluno só precisa entrar de novo.

### Por que fora do c4

É a única peça com login de aluno exposta à internet. No c4 ela divide o host com tudo o que importa. Fora dele,
uma falha no Horizon (ou no Django, ou num plugin) não chega nos segredos do kolla nem no banco. O que **não**
muda: a defesa de verdade continua sendo a API (quota, RBAC, policy). Um Horizon comprometido ainda fala com as
APIs, mas só com o token de quem logou nele.

Também não no idp.maas (Keycloak, OpenBao por perto, certificados) nem como VM dentro do próprio OpenStack
(dependeria da nuvem que ele administra).

### Por que fora do kolla

O kolla aplica a mesma config a todos os hosts do grupo `[horizon]`: um host novo entraria no deploy inteiro, do
repo de outra equipe, e não teria config própria. Fora dele, a config fica no Auth-repo e a VM não depende de
`kolla-ansible`. O custo é o **drift**: em todo upgrade do kolla, trocar a imagem e comparar a config (passo no
README). Se a equipe de deploy topar override de config por host, dá pra trazer pro kolla depois.

## 3. Decisões

| Decisão | Ficou | Por quê |
|---|---|---|
| Virar o padrão do caminho público | **sim, 03/12** (`default_backend horizon_pub_back`) | testado antes atrás de um cookie (§5) |
| Equipe pelo caminho público | **não**: no `cumulus` só aparece o login de convidado, e o HAProxy barra o WebSSO da equipe (`keycloak`) e o genérico no público (403); equipe pela VPN (`eno3.c4.os`) | é o caminho que a equipe já usa; tira o login da equipe da internet |
| Onde fica a VM | host LXD da nimbus (o mesmo do idp, vault…) | ok pro tamanho atual; a nimbus já está com CPU sobrealocada |

**Rollback:** `default_backend horizon_back` no `haproxy.cfg`, aplicar no lugar e HUP (ver o README).

## 4. Load balancer

- **O LB do caminho público já existe:** o HAProxy do idp.maas (TLS, roteamento por caminho, liga/desliga do
  evento, rate limit). Agora ele também faz failover do Horizon (VM → c4).
- **Mais réplicas do Horizon:** é só pôr mais `server` no `horizon_pub_back`. Como cada VM tem memcached próprio, a
  sessão não é compartilhada: precisa de afinidade (`cookie SRV insert indirect nocache`) ou de um memcached
  comum. Não vale agora: o Horizon é leve (só renderiza e chama API).
- **O gargalo é o c4:** controlador único (Keystone, Nova, Neutron, Placement, MariaDB, RabbitMQ) e o kolla com
  `enable_haproxy: no`, então as APIs não têm LB nem HA. Depois de um reboot do c4 tudo cai junto
  ([`reiniciar-servicos.md`](reiniciar-servicos.md)). HA de API é projeto da equipe de deploy (mais controladores
  + `enable_haproxy`/keepalived), não do IAM.
- **Antes de investir:** medir com o `locustfile.py` que já existe no c4, com N alunos simultâneos criando VM, e
  olhar latência do Keystone e do Nova. Se o limite aparecer no Horizon (improvável), réplicas; se no c4, HA do
  controlador.
- **LB pros alunos (Octavia):** fora. Quota 0 e só o provider `ovn` ligado ([política de limites](politica-de-limites.md)).
- **Futuro, não pré-requisito:** separar a borda (HAProxy) do Keycloak, que hoje dividem o idp.maas.

## 5. Teste (03/12/2026)

Primeiro atrás do cookie de teste `horizon_publico=1`; depois da troca do padrão, repetido sem cookie (login pelo
`/evento`, painéis, seletor de projeto, `Host` forjado, POST com senha → 403 no HAProxy, VPN com as 3 opções de login).

| Teste | Resultado |
|---|---|
| Health check do HAProxy na VM | UP; derrubar o container manda o pedido pro c4 (`backup`), visto no log durante um restart |
| `/evento` → Google → Horizon da VM, conta de aluno | ok: entrou direto no projeto, sem tela intermediária |
| Menu lateral | só Computação, Volumes, Rede e Identidade. Sem Magnum, Load Balancers, CloudKitty e *Acesso à API* |
| Seletor de projeto | o projeto do aluno e o `turma-teste` |
| *Disparar Instância* | aparece; desabilitado com "Cota excedida" porque a VM do aluno já ocupa a vaga (esperado) |
| Console noVNC | abre pelo `cumulus` (c4:6080); conecta em ~20 s |
| `Host` forjado | 400 (`ALLOWED_HOSTS`) |
| Login por senha num POST direto à VM (pela VPN) | antes: o Horizon tentava a senha no Keystone. Corrigido com `AUTHENTICATION_PLUGINS` só de token: "No authentication backend" |
| Firewall | sem saída pra internet; c4 → VM:80 bloqueado; idp.maas → VM:80 e nimbus → SSH ok |
| Sem o cookie | volta pro Horizon do c4, sem mudança |

Dois problemas achados e corrigidos no caminho:

- Tirar o painel *Acesso à API* deixava os links de openrc/clouds.yaml do menu do usuário sem destino, e toda
  página dava 500. Desligados (`SHOW_OPENRC_FILE`, `SHOW_OPENSTACK_CLOUDS_YAML`).
- O login por senha (acima).

Os dois Horizons usam o mesmo nome de cookie de sessão (`sessionid`) no mesmo domínio. Trocar de um pro outro
(por exemplo, quando o HAProxy cai pro c4 de reserva) pede login de novo, que é silencioso com a sessão do Keycloak
ainda ativa.
