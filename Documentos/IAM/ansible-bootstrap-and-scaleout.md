# 🛠️ Automação Ansible: Bootstrap Inicial (Day 0) e Expansão de Servidores / Racks (Day 2)

Este documento consolida o ciclo de vida completo de automação gerenciado via Ansible no laboratório **CloudLabs - UFSCar**:
1. **Bootstrap Inicial (Day 0):** Como o Ansible provisiona a infraestrutura do zero quando os servidores estão recém-formatados.
2. **Expansão de Infraestrutura (Day 2 / Scale-Out):** O fluxo técnico passo a passo executado ao adicionar uma nova máquina física, nó de computação ou rack de servidores ao datacenter.

---

## 1. Visão Geral dos Playbooks e Roles

A automação fica sob o diretório [`scripts/`](../../scripts/):

* **[`scripts/ansible-iam/`](../../scripts/ansible-iam/):**
  * `tasks/deploy-openbao.yml`: Implantação do cluster OpenBao HA (Raft storage, unseal Shamir, Root CA interna).
  * `tasks/deploy-tinyproxy.yml`: Implantação do proxy de saída com whitelist para o OpenBao no nó IAM.
  * `tasks/first-deploy.yml` (e role `deploy`): Provisionamento completo da stack Docker (Keycloak, Postgres, HAProxy).
  * `tasks/configure-openbao-proxy-oidc.yml`: Configuração do motor JWT/OIDC no OpenBao.

---

## 2. Fluxo 1: Bootstrap Inicial (Day 0 — Setup do Zero)

Quando a infraestrutura está limpa (servidores recém-provisionados via MAAS), a execução segue uma **ordem estrita de dependências**:

```mermaid
flowchart TD
    subgraph ETAPA1["1. Bootstrap do OpenBao HA (deploy-openbao.yml)"]
        V1["Instalação do pacote .deb e dependências nos 3 nós (vault, vault2, vault3)"]
        V2["Template de configuração Raft (openbao.hcl.j2)"]
        V3["No Líder (vault.maas): bao operator init (Chaves Shamir + Root Token)"]
        V4["Nos Followers (vault2, vault3): bao operator raft join http://vault.maas:8200"]
        V5["Unseal em todos os membros + Configuração do openbao-unseal.service"]
        V6["Habilita PKI Engine (Gera Root CA interna) e popula segredos em secret/iam/*"]
        V1 --> V2 --> V3 --> V4 --> V5 --> V6
    end

    subgraph ETAPA2["2. Setup do Proxy de Saída (deploy-tinyproxy.yml)"]
        T1["Instala Tinyproxy no nó idp.maas :8888"]
        T2["Aplica filtro estrito para token.actions.githubusercontent.com"]
        T3["Configura HTTPS_PROXY no systemd do OpenBao"]
        T1 --> T2 --> T3
    end

    subgraph ETAPA3["3. Deploy da Stack IAM (deploy role / first-deploy.yml)"]
        D1["install-packages.yml: Instala Docker, Compose, Certbot e trust da Root CA"]
        D2["fetch-secrets.yml: Consulta OpenBao :8200 e obtém senhas do Postgres, Keycloak e GitHub"]
        D3["configure-tls.yml: Certbot emite certificado Let's Encrypt para cumulus.dc.ufscar.br"]
        D4["copy-archives.yml: Renderiza docker-compose.yml.j2 e copia o schema do Keycloak"]
        D5["deploy-iam.yml: Sobe containers (Postgres, Keycloak, HAProxy)"]
        D1 --> D2 --> D3 --> D4 --> D5
    end

    ETAPA1 --> ETAPA2 --> ETAPA3
```

### Detalhamento das Tarefas de Bootstrap:

#### Passo 1: OpenBao HA & PKI Root of Trust
```bash
ansible-playbook -i inventory/inventory tasks/deploy-openbao.yml
```
1. Cria os usuários de sistema `openbao:openbao` e pastas `/var/lib/openbao/data` com permissão restrita `0700`.
2. No nó primário (`vault.maas`), roda `bao operator init -key-shares=1 -key-threshold=1 -format=json`.
3. Nos nós secundários (`vault2.maas`, `vault3.maas`), une os membros ao quórum distribuído via `bao operator raft join`.
4. Salva a chave de desbloqueio em `/var/lib/openbao/data/unseal.key` e inicializa o serviço systemd de auto-unseal.
5. Inicializa a engine PKI interna e exporta o certificado público [`cloudlabs-ca.crt`](openbao-secrets-management.md).
6. Cria a política `iam-reader` e grava as credenciais de banco e chaves de API em `secret/data/iam/`.

#### Passo 2: Egress Proxy no IAM
```bash
ansible-playbook -i inventory/inventory tasks/deploy-tinyproxy.yml
```
1. Sobe o daemon `tinyproxy` na porta `8888` de `idp.maas`.
2. Garante que os nós do OpenBao alcancem as chaves JWKS do GitHub Actions sem expor a rede privada à internet.

#### Passo 3: Stack de Serviços IAM
```bash
ansible-playbook -i inventory/inventory tasks/first-deploy.yml
```
1. **`install-packages.yml`:** Instala pacotes base e copia a `cloudlabs-ca.crt` para `/usr/local/share/ca-certificates/`, executando `update-ca-certificates`.
2. **`fetch-secrets.yml`:** Lê em tempo de execução via REST API (`http://vault.maas:8200/v1/secret/data/iam/*`) todas as senhas necessárias.
3. **`configure-tls.yml`:** Executa o Certbot standalone para obter o certificado SSL/TLS de `cumulus.dc.ufscar.br` e compila o arquivo `/etc/ssl/private/haproxy/haproxy.pem` com `chmod 0644`.
4. **`copy-archives.yml`:** Transfere o schema do realm ([`schema-keycloak.json`](../../scripts/ansible-iam/roles/deploy/files/schema-keycloak.json)) e o plugin SPI `keycloak-github-org-validator.jar`.
5. **`deploy-iam.yml`:** Inicia os containers. O Keycloak importa automaticamente o realm `cloudlabs` com os 18 grupos planos e o fluxo híbrido GitHub.

---

## 3. Fluxo 2: Novos Servidores (Day 2 / Scale-Out)

Os nós de computação (OpenStack/Stratus) são provisionados fora deste repositório. Do lado do IAM, um servidor novo só precisa confiar na Root CA interna para falar TLS com os serviços locais:
```yaml
- name: Distribute CloudLabs Internal Root CA
  ansible.builtin.copy:
    src: cloudlabs-ca.crt
    dest: /usr/local/share/ca-certificates/cloudlabs-ca.crt
    mode: '0644'
  notify: update-ca-certificates
```

> **Histórico:** o scale-out do cluster Incus (Cirrus), com `configure-incus.yml`, o LB `scripts/ansible-lb/` e tuplas no OpenFGA, foi removido em 2026-11. O procedimento antigo está no commit `17a36fa`.

---

## 4. Scale-Out do Cluster OpenBao HA (Novo Nó no Cofre)

Se a expansão envolver adicionar uma nova máquina ao próprio cluster de alta disponibilidade do OpenBao (por exemplo, `vault4.maas`):

1. **Adicionar ao Inventário:**
   ```ini
   [vault]
   vault.maas
   vault2.maas
   vault3.maas
   vault4.maas   # <-- Novo nó
   ```
2. **Executar a Role `openbao`:**
   O Ansible instala o `.deb`, gera o `openbao.hcl` com `cluster_addr` apontando para o IP do novo nó e executa o comando Raft Join:
   ```bash
   bao operator raft join http://vault.maas:8200
   ```
3. **Unseal:**
   O script `openbao-unseal.sh` aplica a chave Shamir já existente. O nó sincroniza instantaneamente todo o histórico de segredos via log do Raft e passa a responder como membro Standby do cluster.

---

## 5. Cheat Sheet de Comandos de Operação

| Ação | Comando Ansible |
| :--- | :--- |
| **Setup inicial do OpenBao** | `ansible-playbook -i inventory/inventory tasks/deploy-openbao.yml` |
| **Setup inicial do Tinyproxy** | `ansible-playbook -i inventory/inventory tasks/deploy-tinyproxy.yml` |
| **Setup inicial da Stack IAM** | `ansible-playbook -i inventory/inventory tasks/first-deploy.yml` |
| **Deploy contínuo rotineiro (CI/CD)** | Automático via GitHub Actions (`.github/workflows/deploy.yml`) |
| **Verificar saúde do cluster OpenBao** | `bao operator raft list-peers` |
