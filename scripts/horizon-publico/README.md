# Horizon público dos convidados (`horizon-pub`)

Um segundo Horizon, só pro caminho público (`https://cumulus.dc.ufscar.br`), numa VM própria fora do c4 e
fora do kolla. O Horizon da VPN (`http://eno3.c4.os`, kolla no c4) não muda. Por que e o que falta decidir:
[`Documentos/IAM/analise-horizon-duplo-e-lb.md`](../../Documentos/IAM/analise-horizon-duplo-e-lb.md).

```
internet ──443──▶ HAProxy (idp.maas) ──┬─ / ............... horizon-pub:80 (esta pasta; c4:80 de reserva)
                                       ├─ /v3 WebSSO ....... c4:5000 (Keystone)
                                       ├─ console .......... c4:6080 (noVNC)
                                       └─ /evento/admitir .. c4:8099 (guest-admit)
horizon-pub ──▶ APIs do c4 (5000, 8774, 8776, 8780, 9292, 9696 …), memcached local
```

| | |
|---|---|
| VM | `horizon-pub.maas`: 2 vCPU, 4 GB, 20 GB, Ubuntu 24.04, no host LXD da nimbus (MAAS). `eth0` na rede de PXE, `eth1` em `192.168.200.0/24` |
| Imagem | a mesma do kolla no c4 (`quay.io/openstack.kolla/horizon:2026.1-ubuntu-noble`), trazida por `docker save \| docker load` |
| Config | [`files/`](files/), entregue pelo mecanismo do próprio kolla (`config.json`, `COPY_ALWAYS`) |
| Sessão | memcached local e `SECRET_KEY` própria (gerada na VM, nunca no repo) |
| Firewall | nftables ([`templates/nftables.conf.j2`](templates/nftables.conf.j2)): entra só o idp.maas na 80 e a nimbus no SSH; sai só pro MAAS (DNS/NTP/proxy) e pras APIs do c4 |

**NAT:** o idp.maas chega na rede `192.168.200.0/24` pela nimbus, com NAT. Por isso a VM aceita a origem
`192.168.200.1`, que também é a dos clientes da VPN: quem está na VPN fala direto com a VM, sem passar pelo
HAProxy. Isso é seguro porque a VM não tem login por senha (ver abaixo). Fechar de vez = rota do idp.maas sem NAT.

## Diferenças pro Horizon da VPN

| | VPN (c4) | Público (`horizon-pub`) |
|---|---|---|
| Login | senha, Keycloak SSO, Convidados | **só Convidados UFSCar**. Sem o plugin de senha (`AUTHENTICATION_PLUGINS`), então nem um POST direto com `auth_type=credentials` funciona |
| Painéis | todos | sem Magnum, Load Balancers, CloudKitty e *Acesso à API* (e sem os downloads de openrc/clouds.yaml no menu do usuário) |
| Upload de imagem | sim (o Glance nega pros convidados) | botão some (`HORIZON_IMAGES_UPLOAD_MODE = 'off'`) |
| Hosts aceitos | `*` | só `cumulus`/`cloudlabs` (`ALLOWED_HOSTS`); cookies só HTTPS |
| Fuso | UTC | America/Sao_Paulo |

## Criar a VM (uma vez, na nimbus)

```bash
maas admin vm-host compose 7 hostname=horizon-pub cores=2 memory=4096 storage="root:20(nimbus)" \
  interfaces="eth0:subnet_cidr=192.168.69.0/24;eth1:subnet_cidr=192.168.200.0/24"
# esperar "Ready" (comissionamento), depois:
UD=$(printf '#cloud-config\nssh_authorized_keys:\n  - %s\n' "$(cat ~/.ssh/id_ed25519.pub)" | base64 -w0)
maas admin machines allocate system_id=<id>
maas admin machine deploy <id> distro_series=noble user_data="$UD"
```

## Instalar / atualizar (da nimbus)

```bash
cd <checkout do Auth-repo>/scripts/horizon-publico
ansible-playbook -i inventory.ini deploy.yml
```

O 1º start roda `collectstatic` + `compress` (alguns minutos). O firewall entra por último e se desfaz sozinho
em 2 min se cortar o SSH.

**Upgrade do kolla:** quando o c4 trocar de imagem do Horizon, trocar `horizon_image` no `deploy.yml`, rodar de
novo e comparar o `_9998-kolla-settings.py` novo do c4 com [`files/_9998-publico-settings.py`](files/_9998-publico-settings.py).

## Colocar no ar (HAProxy do idp.maas)

No [`haproxy.cfg`](../ansible-iam/roles/deploy/files/haproxy.cfg), o backend `horizon_pub_back` aponta pra VM,
com o Horizon do c4 de reserva (`backup`) se o health check da VM falhar.

- **Hoje (desde 03/12):** `default_backend horizon_pub_back`: todo o caminho público vai pra VM. A equipe entra
  pela VPN.
- **Rollback:** `default_backend horizon_back` (o Horizon do c4 direto).
- **Testar outra VM antes de trocar:** uma linha `use_backend <backend novo> if { req.cook(horizon_publico) -m str 1 }`
  antes do `default_backend` e, no navegador, `document.cookie = "horizon_publico=1; path=/; secure"` (pra voltar,
  `max-age=0`). Foi assim que esta VM foi testada.
- **Aplicar:** no idp.maas, `haproxy -c` no arquivo novo, `sudo sh -c 'cat novo > /opt/iam/haproxy.cfg'` (no
  lugar: o arquivo é bind mount) e `sudo docker kill -s HUP haproxy`. Rollback: o mesmo com o arquivo anterior.

## Conferir

```bash
ssh ubuntu@horizon-pub.maas 'sudo docker ps; sudo docker logs --tail 20 horizon; sudo nft list table inet horizon_publico'
```
