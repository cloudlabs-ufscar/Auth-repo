# Arquitetura Geral do Sistema IAM

Este documento descreve a topologia, os componentes e os fluxos de autenticação, autorização e gerenciamento de segredos que compõem a infraestrutura de Identidade e Acesso (IAM) do **CloudLabs UFSCar**.

---

## 1. Visão dos Componentes

A infraestrutura é distribuída entre serviços conteinerizados no servidor de IAM (`cumulus.dc.ufscar.br` / `idp.maas` / `200.18.99.87`), o cluster de segredos e autoridade de certificação **OpenBao HA** (`vault.maas`, `vault2.maas`, `vault3.maas`), o nó bastion de orquestração (`nimbus.dc.ufscar.br:2002`) e o cluster computacional **Stratus** (OpenStack).

### A. Keycloak (Provedor de Identidade - IdP)
* **Versão:** `quay.io/keycloak/keycloak:25.0.1` (Quarkus-based).
* **Função:** Ponto central de autenticação e federação de identidades.
* **Realm Principal:** `cloudlabs`.
* **Mecanismos de Login Suportados:**
  1. **Nativo:** Usuário e senha armazenados no banco local (`postgres-keycloak`).
  2. **Federado (Social):** Provedor de identidade externo via **GitHub OAuth**, utilizando escopos `openid user:email read:org`.
* **Estratégia de Inicialização:** Executado com `--import-realm`. No Keycloak, a flag de importação usa internamente a estratégia `IGNORE_EXISTING`, o que significa que o arquivo `realm.json` só é consumido na criação de um banco virgem; reboots subsequentes preservam integralmente senhas, sessões e usuários existentes no PostgreSQL.

### B. Plugin SPI `keycloak-github-org-validator`
* **Localização no container:** `/opt/keycloak/providers/keycloak-github-org-validator.jar`.
* **Função:** Intercepta o primeiro login federado via GitHub OAuth (`First Broker Login`). Valida se o usuário pertence à organização `cloudlabs-ufscar` na API do GitHub antes de persistir o usuário no PostgreSQL e força a criação de uma senha local (`UPDATE_PASSWORD`). Detalhes completos em [github-federation-and-onboarding.md](github-federation-and-onboarding.md).

### C. HAProxy (Proxy Reverso e Terminação TLS)
* **Versão:** `haproxy:2.8-alpine`.
* **Função:** Exposição segura e terminação SSL/TLS externa.
* **Portas Externas:**
  * `443` / `8443`: Tráfego seguro HTTPS redirecionando para a porta interna `8080` do Keycloak.
  * `80`: Desafio HTTP-01 do Certbot para renovação de certificados Let's Encrypt.
* **Certificados:** Gerenciados via Certbot com script de renovação automática agendado no cron duas vezes ao dia (`renew-cert.sh`).

### D. OpenBao HA & PKI Root of Trust (Gestão de Segredos & Autoridade CA)
* **Versão:** `OpenBao 2.1.0` (Linux Foundation).
* **Nós do Cluster:** `vault.maas`, `vault2.maas` e `vault3.maas` (resolução DNS gerenciada pelo MAAS).
* **Consenso e Armazenamento:** Storage backend Raft nativo, com failover automático e replicação síncrona.
* **Auto-Unseal:** Serviço systemd oneshot (`openbao-unseal.service`) nos três nós para recuperação automática após reinicialização.
* **PKI Secrets Engine (Root CA):** Emissão e custódia da `CloudLabs Internal Root CA` (validade de 15 anos: 2026–2041). O certificado público é distribuído e confiado no sistema operacional (`/usr/local/share/ca-certificates/`) de todos os nós de infraestrutura.
* **Controle de Acesso:** Políticas de menor privilégio (`iam-reader`) fornecendo segredos sob demanda para os playbooks do Ansible sem dados estáticos no Git.

### E. Cluster Computacional Stratus (OpenStack IaaS)
* **Cluster Stratus:** Composto por nós dedicados bare-metal (antigos `c4`, `c5`, `c6` no MAAS).
* **Função:** Plataforma de computação em nuvem IaaS completa (OpenStack Keystone, Nova, Neutron).
* **Modelo IAM:** Utilizará o **Keystone** como núcleo de identidade, integrando-se via federação OIDC com o Keycloak e utilizando a Root CA do OpenBao para proteção e mTLS dos endpoints de API.

---

## 2. Fluxos de Autenticação

O passo a passo do login OIDC (senha local ou GitHub) está em [fluxo-autenticacao.md](fluxo-autenticacao.md). O acesso do CI aos segredos está em [github-oidc-openbao-flow.md](github-oidc-openbao-flow.md).

A autorização fica a cargo de cada consumidor. O OpenStack (Keystone) mapeia os grupos do Keycloak para papéis por projeto; não existe mais um PDP central.

> **Histórico:** até 2026-11 havia um cluster Incus (Cirrus) autorizado via OpenFGA (ReBAC). Incus e OpenFGA foram removidos; o estado anterior está no commit `17a36fa`.

---

## 3. Estratégia de Deploy CI/CD: Bastion Nimbus vs. Deploy Direto no `idp.maas`

Na arquitetura de entrega contínua, duas abordagens são contempladas para a execução dos playbooks de automação:

### Abordagem A: Orquestração Centralizada via Bastion Nimbus (Atual)
- O GitHub Actions conecta via SSH na porta `2002` do **Nimbus**.
- O Nimbus atua como a controladora centralizada do laboratório, executando os playbooks Ansible tanto para o servidor de IAM (`idp.maas`) quanto para os nós de infraestrutura (`vault*.maas`).
- **Vantagem:** Ponto único de auditoria e controle de comandos operacionais do datacenter.

### Abordagem B: Deploy Direto no Servidor de IAM `idp.maas` (Evolução Arquitetural)
- O GitHub Actions conecta diretamente via SSH na porta `22` do **`idp.maas`** (`200.18.99.87`).
- O deploy da stack IAM (Keycloak, HAProxy) roda localmente no próprio servidor, sem depender da disponibilidade do Nimbus.
- O `idp.maas` comunica-se com o cluster OpenBao **exclusivamente via API HTTP (`:8200`)** na rede privada `.69`, **sem possuir chaves SSH para o servidor do cofre**.
- **Vantagem de Segurança:** Desacoplamento total de privilégios. Se o servidor de IAM ou a pipeline sofrerem qualquer comprometimento, o atacante **não possui acesso shell (porta 22) ao cofre OpenBao**, ficando o raio de explosão (*blast radius*) estritamente restrito às permissões concedidas pela política da API (`iam-reader`).
