# Plano de testes: o que o convidado consegue (e não consegue) fazer

> Executado em 03/12/2026 com a conta de aluno do dono do IAM, logada pelo `/evento`. Os pedidos foram feitos pelo
> próprio Horizon (as mesmas chamadas que os botões fazem), com a sessão do aluno. Desenho:
> [convidados-e-acesso-publico.md](convidados-e-acesso-publico.md). Limites: [politica-de-limites.md](politica-de-limites.md).

## Pode

| Ação | Resultado |
|---|---|
| Login pelo `/evento` (1º acesso, página de espera) | ok: *Disparar Instância* aparece sem sair e entrar de novo |
| Criar 1 VM por imagem (`ubuntu-cloud`, `m1.medium`, `evento-net`, sem volume) | ok: Ativo em < 1 min |
| Console noVNC pelo endereço público | ok |
| Senha por `#cloud-config` | ok |
| `sudo apt update` (saída pela internet via SNAT) | ok |
| Projeto da turma (`turma-teste`, pelo grupo do Keystone) | ok: aparece no seletor depois de entrar pelo `/evento`, *Disparar Instância* liberado, quota de 2 VMs ([desenho §4.1](convidados-e-acesso-publico.md#41-turmas-projeto-compartilhado)) |

## Não pode

| Ação | Esperado | Obtido |
|---|---|---|
| 2ª VM | quota | 403 `Quota exceeded` |
| Alocar IP flutuante (pool `ext`) | quota 0 | 409 `Quota exceeded` |
| Criar rede | quota 0 | 409 `Quota exceeded for resources: ['network']` |
| Criar roteador | quota 0 | não criado (lista de roteadores continua vazia) |
| Snapshot da VM (VM → imagem) | policy do Glance | 403 `not authorized to complete add_image` |
| Import de imagem por URL | policy do Glance | 403 `not authorized to complete add_image` |
| Upload de imagem | policy do Glance | nenhuma imagem criada; mesma regra `add_image` |
| Load balancer | quota 0 | 400 com o provider padrão do Horizon: o `amphora` não está ligado, só o `ovn` (barrado antes da quota). Pelo `ovn` vale a quota do Octavia, que é 0 em tudo (conferida no c4, sem teste ao vivo) |
| Cluster Magnum | sem rede/FIP próprios | nenhum cluster criado (o Horizon devolve 500 `'rollback'`) |
| Snapshot de volume | quota 0 | não testado: o aluno não tem volume |
| Alcançar a VM de outro aluno | SG `default` fechado | conferido pelas regras (entrada só do próprio grupo), sem teste VM a VM: precisa de 2ª conta |

**Sobras dos testes:** nenhuma. Conferido no c4 depois: o projeto tem só a VM (Ativa, sem tarefa presa) e a porta
dela; nenhuma imagem, volume, snapshot, rede, router, IP flutuante, load balancer ou cluster.

## Achados

- **Uma rede compartilhada de outro projeto aparece pro aluno** na etapa *Redes*, ao lado da `evento-net`. A
  correção é com o dono da rede. O manual manda escolher só `evento-net`.
- **Templates do Magnum visíveis** (`k8s-ubuntu`…): o aluno vê, mas não consegue criar cluster.
- **Sair não encerra o login do Google.** No mesmo navegador, o próximo `/evento` entra direto na conta anterior.
  O manual manda usar janela anônima em computador compartilhado.

## Pendências de teste

- Teste VM a VM entre dois alunos (precisa de outra conta `@estudante`).
- Login com `@ufscar.br` (professor) e recusa de Gmail, com outras pessoas.
- Token do realm `cloudlabs` apresentado ao IdP `keycloak-convidados` do Keystone: tem que ser recusado (o
  `remote_id` não bate).
- **CLI do aluno.** Hoje não existe. O caminho certo é o mesmo login da web, por *device authorization grant*:
  plugin `v3oidcdeviceauthz` do keystoneauth, client público com device grant no realm `convidados`, e o Keystone
  aceitando Bearer token desse realm (hoje o `mod_auth_openidc` só valida o realm `cloudlabs`). Pela internet ainda
  exigiria expor as APIs. Sem segredo guardado, ao contrário da *application credential*.
