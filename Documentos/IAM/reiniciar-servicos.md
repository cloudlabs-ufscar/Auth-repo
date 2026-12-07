# Reiniciar serviços (OpenStack no c4 e IAM no idp.maas)

> Runbook curto pra quando algo cai. Acesso: `ssh nimbus` e de lá `ssh ubuntu@c4.os` / `ssh ubuntu@idp.maas`.
> No c4 o `ubuntu` não está no grupo `docker`: use `sudo docker …`.

## 1. APIs do OpenStack depois de um reboot do c4

### Sintoma

Horizon com erro 500 ou "Unable to retrieve…", `openstack server list` com 500, VM que não sobe. No log de uWSGI da
API aparece `no python application found` em toda requisição.

### O que aconteceu em 02/12 (e em 13/11)

1. O c4 travou às 15:38 UTC (o journal termina sem desligamento limpo, com os OSDs do Ceph sem resposta da rede de
   storage) e voltou às 16:45 UTC, num reinício forçado.
2. O MariaDB abriu a porta 3306 antes de estar pronto pra consultas.
3. O drop-in `10-wait-for-mariadb.conf` só espera o **TCP** da 3306, então liberou as APIs cedo.
4. O `placement_api` tentou conectar no banco ao carregar a aplicação, falhou (16:56) e o uWSGI **seguiu de pé sem
   aplicação**: 500 em tudo. O container não caiu, então o `Restart=always` do systemd não fez nada.
5. Sem o placement, `nova_scheduler` e `nova_compute` ficaram reiniciando em loop.
6. Às 18:41 alguém reiniciou à mão `placement_api`, `nova_*`, `neutron_server` e `cinder_api`, e tudo voltou.

**De novo em 05/12:** c4, c5 e c6 pararam juntos às 13:47 UTC e voltaram às 15:16–15:17 UTC, junto com a nimbus. O
journal corta sem desligamento limpo, com os OSDs do Ceph já sem resposta, como em 02/12. Parece queda de energia ou
de infraestrutura na sala (não confirmado). Na volta:

- O `neutron_server` subiu sem a aplicação e o `nova_metadata` ficou *unhealthy*. Só foi notado em 07/12: 500 em
  `openstack network list` e `openstack server list`, com o resto das APIs respondendo.
- **Corrigido em 07/12** reiniciando só os dois (`kolla-neutron_server-container` e `kolla-nova_metadata-container`):
  *healthy* em 16 s, sem mexer no resto.
- As VMs que estavam ligadas ficaram em `SHUTOFF`: o c4 não tem `resume_guests_state_on_host_boot` (c5 e c6 não
  conferidos). Quem precisar liga de novo com `openstack server start`.

### Diagnóstico (2 min)

```bash
# no c4
sudo docker ps --format '{{.Names}} {{.Status}}' | grep -vE '\(healthy\)|ceph-|obs-'   # o que não está healthy
sudo docker inspect -f '{{.State.Health.Status}}' mariadb                              # precisa ser healthy
sudo grep -c 'no python application found' /var/log/kolla/*/*uwsgi*.log                # API sem aplicação carregada
source ~/admin-openrc.sh
openstack compute service list        # nova-scheduler/conductor/compute "up"
openstack network agent list
openstack volume service list
# cada API responde algo diferente de 500 (200/300/401 = ok)
for u in 5000 8774 8780 9696 9292 8776 9511 9876 8889; do
  printf '%s ' $u; curl -s -o /dev/null -w '%{http_code}\n' --max-time 30 http://192.168.200.254:$u/
done
```

### Correção

Primeiro o banco e a fila, depois as APIs, na ordem de dependência. Use o **systemd**, não `docker restart`: a unit
roda o `ExecStartPre` (espera do banco) e não briga com o `Restart=always`.

```bash
sudo docker inspect -f '{{.State.Health.Status}}' mariadb     # esperar "healthy" antes de seguir
sudo docker inspect -f '{{.State.Health.Status}}' rabbitmq
r() { for s in "$@"; do sudo systemctl restart kolla-$s-container; done; }
r keystone keystone_httpd
r placement_api
r nova_api nova_metadata nova_conductor nova_scheduler nova_novncproxy nova_compute
r neutron_server neutron_rpc_server neutron_periodic_worker
r glance_api
r cinder_api cinder_scheduler cinder_volume
r magnum_api magnum_conductor octavia_api cloudkitty_api
r horizon
```

Reinicie só o que o diagnóstico apontou (no 02/12 bastaram `placement_api`, `nova_*`, `neutron_server` e
`cinder_api`). Nos computes (c5/c6), `nova_compute` volta sozinho quando o placement volta. Se não voltar:
`sudo systemctl restart kolla-nova_compute-container`.

### Por que o drop-in não bastou / correção definitiva (time de deploy)

- **Esperar o banco pronto, não a porta.** O container `mariadb` já tem healthcheck (`--connect --galera_online`).
  Trocar o teste do `/usr/local/sbin/kolla-wait-for-mariadb` por:
  `until [ "$(docker inspect -f '{{.State.Health.Status}}' mariadb)" = healthy ]; do sleep 5; done`
- **uWSGI sai se a aplicação não carregar.** Pôr `need-app = true` nos `*-uwsgi.ini` das APIs, por override do
  kolla. Assim o container cai, o systemd reinicia em 11 s e a API se recupera sozinha.
- **Sem reboot automático** nos nós do kolla: desligar o reboot do unattended-upgrades/needrestart e fazer em janela.
  (Não foi a causa em 02/12, mas um reboot desses cai no mesmo problema.)

## 2. Horizon do c4 com 500 depois de redeploy/reconfigure

Normalmente é o cache de CSS/JS comprimido velho.

```bash
sudo docker exec horizon /var/lib/kolla/venv/bin/python /var/lib/kolla/venv/bin/manage.py compress --force
sudo systemctl restart kolla-horizon-container
```

## 3. IAM no idp.maas (HAProxy, Keycloak)

Tudo em `/opt/iam` (compose em 0600: use `sudo`).

```bash
cd /opt/iam
sudo docker compose ps
# HAProxy: validar e recarregar sem derrubar conexões
sudo docker exec haproxy haproxy -c -f /usr/local/etc/haproxy/haproxy.cfg
sudo docker kill -s HUP haproxy
# Keycloak (logins falham por ~1 min)
sudo docker compose restart keycloak
sudo docker compose logs --since 5m keycloak | tail
```

- O `haproxy.cfg` é montado como **arquivo único**. Editar com `cp`/`mv` troca o inode e o container continua vendo o
  arquivo velho. Editar no lugar (`sudo sh -c 'cat novo > /opt/iam/haproxy.cfg'`) e dar HUP. Se mesmo assim não
  pegar: `sudo docker compose restart haproxy` (derruba as conexões abertas por 1–2 s).
- Flags e páginas do evento ficam em `/opt/iam/haproxy-flags/` (diretório montado: pode editar normal).

## 4. Admissão dos convidados (c4)

```bash
systemctl status guest-reconciler.timer guest-admit --no-pager
journalctl -u guest-reconciler -u guest-admit --since -30min
sudo systemctl start guest-reconciler.service     # roda uma vez agora
sudo systemctl restart guest-admit                # gatilho da página de espera (:8099)
cat /var/lib/guest-reconciler/evento              # aberto | fechado
```

## 5. Horizon público (VM `horizon-pub`)

O `cumulus` vai pra esta VM ([`scripts/horizon-publico`](../../scripts/horizon-publico/README.md)). Se ela cair, o
HAProxy manda pro Horizon do c4 sozinho (health check a cada 10 s); o aluno só entra de novo pelo link.

```bash
ssh nimbus            # depois:
ssh ubuntu@horizon-pub.maas
cd /opt/horizon-publico
sudo docker compose ps                     # healthy?
sudo docker compose logs --since 10m horizon | grep -v 'GET /static' | tail -40
sudo docker compose restart horizon        # ~30 s até o login responder
sudo systemctl status memcached --no-pager # sessões (reiniciar = todo mundo entra de novo)
```

- **500 em toda página:** o traceback está no `docker compose logs`. Mudou config? Rodar de novo o `deploy.yml` (ele
  recria o container; o `collectstatic`/`compress` roda sozinho quando a config muda).
- **VM inteira fora:** no MAAS (`maas admin machines read hostname=horizon-pub`) ou no host LXD da nimbus. Enquanto
  isso o c4 atende; não precisa mexer no HAProxy.
- **Tirar a VM do ar de propósito:** `default_backend horizon_back` no `haproxy.cfg` (§3).

## 6. VPN do notebook

`sudo systemctl restart wg-quick-wg0` e `ping -c1 10.0.36.1`. Não usar o perfil `wg0` do NetworkManager.
