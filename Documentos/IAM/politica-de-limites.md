# Política de limites dos convidados (evento público)

> O que um convidado (`@estudante.ufscar.br` ou `@ufscar.br`) pode usar no OpenStack, onde isso está escrito e como mudar.
> Desenho geral do evento: [convidados-e-acesso-publico.md](convidados-e-acesso-publico.md).

## 1. Resumo

| Limite | Valor hoje | Onde está | Quem aplica |
|---|---|---|---|
| Quem entra | e-mail `@estudante.ufscar.br` (alunos) ou `@ufscar.br` (professores e servidores) | [`convidados-mapping.json`](../../scripts/configure-openstack/files/convidados-mapping.json) (regex) + `hostedDomain` do IdP Google no realm `convidados` | Keystone (mapping) e Keycloak |
| Projeto | 1 por aluno, nome = e-mail, domínio `convidados` | mapping (autoprovisiona com role `reader`) | Keystone |
| VMs | 1 VM, 2 vCPU, 4 GB de RAM | [`guest-quota.json`](../../scripts/configure-openstack/files/guest-quota.json) → `compute` | `guest-reconciler` |
| Disco | 1 volume de até 20 GB, só no tipo `ceph-rbd`; 0 snapshot, 0 backup | `guest-quota.json` → `volume`, `default_volume_type` | `guest-reconciler` |
| Rede | nada próprio: 0 rede, 0 subnet, 0 router, 0 floating IP; 3 portas, 3 SGs, 30 regras | `guest-quota.json` → `network` | `guest-reconciler` |
| Rede do evento | `evento-net` compartilhada (RBAC por projeto), saída pra internet por SNAT | `guest-reconciler.py` (`share_network`) | `guest-reconciler` |
| Isolamento entre alunos | SG `default` só aceita entrada do próprio grupo; sem IP público e sem VPN (acesso pelo console) | `guest-reconciler.py` (`close_default_sg`) | `guest-reconciler` |
| Load balancer | 0 | `guest-quota.json` → `load_balancer` | `guest-reconciler` |
| Turma (projeto compartilhado) | quota de convidado × `vagas` (padrão 2, máx. 30) em VMs, vCPU, RAM, volumes, GB e portas; o resto igual (0 FIP, rede, router, LB); `evento-net` e SG fechado como no projeto do aluno | [`guest-team.py`](../../scripts/configure-openstack/files/guest-team.py) (`SCALED`, `MAX_VAGAS`) | [`guest-team.yml`](../../scripts/configure-openstack/guest-team.yml) |
| Imagens | não sobe imagem nem gera imagem (snapshot de VM, volume → imagem, import por URL); usa o catálogo público | `deploy-openstack-metal`: `etc/kolla/config/glance/policy.yaml` (`add_image`) e `etc/kolla/config/horizon/glance_policy.yaml` | Glance (policy) e Horizon (esconde os botões) |
| Boot por volume | desligado por padrão no *Launch Instance* | `deploy-openstack-metal`: `_9999-custom-settings.py` (`LAUNCH_INSTANCE_DEFAULTS`) | Horizon |
| Sessão | Keycloak: 2 h sem uso, 10 h no máximo | [`schema-convidados.json`](../../scripts/ansible-iam/roles/deploy/files/schema-convidados.json) (`ssoSession*`) | Keycloak |
| Login | só Google; sem senha local, sem editar e-mail | `schema-convidados.json` + [`guest-realm.yml`](../../scripts/configure-openstack/guest-realm.yml) | Keycloak |
| Gatilho de admissão | 5 POST/min por sessão, 120/min por IP | [`haproxy.cfg`](../../scripts/ansible-iam/roles/deploy/files/haproxy.cfg) (`st_admitir_*`) | HAProxy (idp.maas) |
| Liga/desliga | admissão só com o evento `aberto` | `/var/lib/guest-reconciler/evento` (c4) e `haproxy-flags/evento.map` (idp.maas) | [`guest-event.yml`](../../scripts/configure-openstack/guest-event.yml) |

## 2. Como funciona

1. **1º login.** O mapping cria o usuário e o projeto `<e-mail>` com a role `reader`. Com `reader` não dá pra criar
   nada, então a quota padrão do OpenStack (10 VMs, 1000 GB…) nunca chega a valer.
2. **Admissão.** O `guest-reconciler` (c4, timer de 20 s, ou na hora pelo `/evento/admitir` da página de espera) pega
   cada projeto do domínio `convidados` sem a tag `admitido` e, **só se a admissão estiver aberta**:
   1. aplica `guest-quota.json` (inclusive o tipo de volume padrão do projeto);
   2. compartilha a `evento-net` com o projeto;
   3. fecha o SG `default` do projeto (entrada só do próprio grupo);
   4. põe o dono nas turmas que listam o e-mail dele;
   5. dá `member` ao dono;
   6. põe a tag `admitido`.

   A ordem garante que o `member` só chega depois da quota. Se um passo falha, a tag não entra e o próximo ciclo
   refaz tudo (todos os passos são idempotentes).
3. **Depois de admitido,** o reconciler não mexe mais no projeto (a exceção é `--isolar-admitidos`, que só fecha o SG `default`, rodado uma vez à mão). Mudar o JSON **não** muda quem já entrou (ver §3).
4. **Turmas** já nascem com a tag `admitido` (o `guest-team.py` faz quota, rede e SG antes de dar `member` ao
   grupo). Mudar `vagas`: rodar o `guest-team.yml` de novo com o valor novo.

O que não é quota é policy: imagem (Glance), botões do Horizon, login (Keycloak). Essas valem pra todo o domínio
`convidados` na hora em que forem aplicadas, inclusive pra quem já entrou.

## 3. Como mudar

**Quota (`guest-quota.json`).** Os nomes das chaves são os do `openstack quota set` / SDK. No Cinder, `volumes_<tipo>`
e `gigabytes_<tipo>` limitam por tipo de volume.

```bash
# 1. editar scripts/configure-openstack/files/guest-quota.json e commitar
# 2. instalar no c4 (copia pra /etc/guest-reconciler/guest-quota.json)
ansible-playbook -i <inventario> scripts/configure-openstack/configure-openstack-oidc.yml
# 3. reaplicar em quem já foi admitido: tirar a tag; o reconciler refaz em até 20 s
#    (só com a admissão aberta). No c4, com o admin-openrc:
for p in $(openstack project list --domain convidados -f value -c ID); do
  openstack project set --remove-tag admitido "$p"
done
```

Pra um aluno só, direto: `openstack quota set --instances 2 --cores 4 --ram 8192 <projeto>`. Vale até o fim do evento.
Se a tag for tirada depois, o reconciler volta pro JSON.

**Imagens / Horizon.** São arquivos do `deploy-openstack-metal` (repo da equipe de deploy). Editar, abrir PR e aplicar
com `kolla-ansible reconfigure --tags glance,horizon` a partir do `os-deploy-helper`, sem Rally nem experimento rodando.

**Login.** `schema-convidados.json` só vale num Keycloak novo. No que já existe, rodar `guest-realm.yml`
(idempotente).

**Quem entra.** Trocar a regex em `convidados-mapping.json` e rodar `configure-openstack-oidc.yml`. O IdP Google também
filtra por `hostedDomain`: mudar junto o `HOSTED_DOMAINS` do `guest-realm.py` (e rodar `guest-realm.yml`) e o
`schema-convidados.json`. Professor e aluno têm a mesma quota; pra diferenciar, o reconciler teria que escolher o JSON
pelo domínio do e-mail.

## 4. O que mais dá pra limitar

| Alavanca | Onde | Estado |
|---|---|---|
| Flavors que o aluno vê | flavor privado + `openstack flavor set --project` | não usado: o aluno vê todos os públicos, e a quota barra os grandes com erro de quota. Recomendado: flavors de evento privados, liberados pelo reconciler |
| Tipos de volume que o aluno vê | tipo privado + `volume type set --project` | hoje a quota zera `lvm-1` e `__DEFAULT__` |
| Banda | QoS do Neutron na `evento-net` (`network qos policy`) | não usado. Recomendado antes de evento grande: o SNAT sai pelo mesmo link do campus |
| Destinos de saída | regras no router/SG da `evento-net` | não usado (saída livre) |
| Regras de SG do aluno | policy do Neutron (`create_security_group_rule`) | não usado: o aluno pode abrir a própria VM. Pendência ([§12 do desenho](convidados-e-acesso-publico.md#12-pendências-da-rede-dos-convidados)) |
| Acesso à VM sem IP público | VPN com login OIDC | pendência ([§12 do desenho](convidados-e-acesso-publico.md#12-pendências-da-rede-dos-convidados)) |
| Redes compartilhadas de outros projetos | RBAC do Neutron | uma aparece pro aluno ([plano de testes](plano-de-testes-convidados.md)); correção com o dono da rede (RBAC por projeto em vez de `*`) |
| Magnum | `openstack coe quotas` | a conferir; sem rede/router/FIP próprios, criar cluster não deveria fechar |
| Imagens por contagem/tamanho | unified limits (`image_count_total`…) | não usado (o Glance daqui não liga `use_keystone_limits`); a policy já bloqueia |
| Duração da sessão | `ssoSession*` no realm `convidados` | 2 h sem uso / 10 h no máximo |
| Taxa de requisições | stick tables no HAProxy | só no gatilho de admissão |
| Duração do evento | `guest-event.yml -e evento=fechado` / `encerrar` | manual |

## 5. Conferir

```bash
# no c4, com o admin-openrc
openstack project list --domain convidados --not-tags admitido   # esperando admissão
openstack quota show <projeto>
openstack network rbac list --long | grep evento-net
journalctl -u guest-reconciler -u guest-admit --since -1h   # admissões
cat /var/lib/guest-reconciler/evento                         # aberto | fechado
```
