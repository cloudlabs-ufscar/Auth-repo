# Manual do estudante: sua VM no CloudLabs UFSCar

Você ganha um projeto próprio no OpenStack da UFSCar, com espaço pra **uma máquina virtual**.
Tudo pelo navegador, com a sua conta Google da UFSCar (`@estudante.ufscar.br` ou `@ufscar.br`).

> Os nomes dos botões abaixo são os do painel em português (navegador em pt-BR). Em inglês, entre parênteses.
> A versão em PDF, com as telas, é distribuída pela equipe do evento.

## 1. Entrar

1. Abra **https://cumulus.dc.ufscar.br/evento** (ou o QR code do evento).
2. Entre com a sua conta Google da UFSCar: **@estudante.ufscar.br** (alunos) ou **@ufscar.br** (professores).
   Conta pessoal (Gmail) não entra. Se o navegador já está logado nessa conta, o Google nem aparece.
3. No primeiro acesso aparece **"Preparando seu projeto…"** por alguns segundos. Espere: a página segue sozinha.
4. Você cai na *Visão Geral* do seu projeto. O nome do projeto é o seu e-mail.

**Computador compartilhado (laboratório):** use uma **janela anônima** e feche-a no fim. *Sair* do painel não
encerra o login do Google, e o próximo que abrir o link entraria no seu projeto.

## 2. O que você tem

*Projeto → Computação → Visão Geral* mostra o quanto você já usou.

| | |
|---|---|
| Máquinas | 1 VM com até 2 vCPU e 4 GB de RAM |
| Disco | o da própria VM (20 GB no `m1.medium`); volume extra de até 20 GB |
| Rede | `evento-net`, com saída pra internet (dá `apt install`) |
| IP público | não tem (*IPs Flutuantes* = 0): a VM não recebe conexão de fora. O acesso é pelo **console** no navegador |
| Imagens | as do catálogo (Ubuntu e CirrOS). Não dá pra subir imagem própria |

## 3. Criar a VM

*Projeto → Computação → Instâncias →* **Disparar Instância** (*Launch Instance*). Um assistente abre com as
etapas na coluna da esquerda; só estas importam:

1. **Detalhes:** em *Nome da Instância*, dê um nome (ex.: `minha-vm`). **Avançar**.
2. **Origem:** *Selecionar origem da Inicialização* = **Imagem**; *Criar um Novo Volume* = **Não** (já vem assim).
   Em *Disponível*, clique na seta **↑** da imagem:
   - **`ubuntu-cloud`** (Ubuntu 24.04 LTS), pra trabalhar de verdade;
   - `cirros-0.6.2-x86_64-disk.img`, se só quer ver uma VM subir (bem pequena, sobe em segundos).
3. **Flavor:** seta ↑ no **`m1.medium`** (2 vCPU, 4 GB, 20 GB) ou `m1.small` (2 vCPU, 2 GB). Pra CirrOS, `m1-nano`.
   Os que aparecem com ⚠ passam da sua quota e dão erro.
4. **Redes:** seta ↑ na **`evento-net`**. Se aparecer outra rede, não escolha.
5. **Configuração** (só Ubuntu): em *Script de Customização*, cole e troque a senha:

   ```yaml
   #cloud-config
   password: troque-esta-senha
   chpasswd:
     expire: false
   ```

   Sem isso você não entra no Ubuntu pelo console: a imagem não tem senha padrão.
6. **Disparar Instância.** Em menos de 1 minuto o *Status* fica **Ativo**. O botão de criar vira
   *Disparar Instância (Cota excedida)*: é o limite de 1 VM.

## 4. Acessar pelo console

*Instâncias →* clique no nome da VM → aba **Console** → **Clique aqui para mostrar somente o console**.
Clique dentro da tela preta antes de digitar.

| Imagem | Usuário | Senha |
|---|---|---|
| Ubuntu | `ubuntu` | a do seu `#cloud-config` |
| CirrOS | `cirros` | aparece na tela de login do console |

Dentro da VM: `sudo apt update` e `sudo apt install …` funcionam normalmente.

## 5. Problemas comuns

| Aconteceu | Faça |
|---|---|
| *Cota excedida* (*Quota exceeded*) ao criar | Você já tem uma VM. Apague a antiga (*Instâncias →* ▾ → *Excluir Instância*) e, se houver, o volume em *Volumes* |
| VM em **Erro** | Apague e crie de novo, com *Criar um Novo Volume* = **Não** |
| Não aparece *Disparar Instância* | Menu do seu e-mail (canto superior direito) → **Sair**, e entre de novo pelo link `/evento` |
| Console preto ou sem resposta | Clique dentro dele e aperte Enter; se não voltar, recarregue a página |
| Pediu login de novo | A sessão cai depois de 2 h parado (ou 10 h no total). Entre de novo pelo link |
| *"O acesso público está fechado"* | O evento está pausado. Volte no horário do evento |
| *Associar IP Flutuante* dá erro | Esperado: o evento não dá IP público (quota 0) |

## 6. Regras

- Uso acadêmico. Nada de mineração, spam, varredura de rede ou ataque a outros sistemas: a saída é pela rede da UFSCar.
- A VM dos colegas está na mesma rede. Não abra o seu *Grupo de Segurança* sem motivo.
- **No fim do evento tudo é apagado** (VM, discos, projeto). Guarde o que for seu fora da VM (por exemplo, `git push`).
