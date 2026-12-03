# Manual do estudante: sua VM no CloudLabs UFSCar

Você ganha um projeto próprio no OpenStack da UFSCar, com espaço pra **uma máquina virtual**.
Tudo pelo navegador, com a sua conta Google da UFSCar (`@estudante.ufscar.br` ou `@ufscar.br`).

## 1. Entrar

1. Abra **https://cumulus.dc.ufscar.br/evento** (ou o QR code do evento).
2. Entre com a sua conta Google da UFSCar: **@estudante.ufscar.br** (alunos) ou **@ufscar.br** (professores).
   Conta pessoal (Gmail) não entra.
3. No primeiro acesso aparece **"Preparando seu projeto"** por alguns segundos. Espere: a página segue sozinha.
4. Você cai no painel do seu projeto (o nome do projeto é o seu e-mail).

Se o botão **Launch Instance** não aparecer em *Project → Compute → Instances*: clique no seu e-mail (canto superior
direito) → **Sign Out** e entre de novo pelo link do passo 1.

## 2. O que você tem

| | |
|---|---|
| Máquinas | 1 VM com até 2 vCPU e 4 GB de RAM |
| Disco | até 20 GB |
| Rede | `evento-net`, com saída pra internet (dá `apt install`) |
| IP público | não tem: a VM não recebe conexão de fora. O acesso é pelo **console** no navegador |
| Imagens | as do catálogo (Ubuntu e CirrOS). Não dá pra subir imagem própria nem tirar snapshot |

## 3. Criar a VM

*Project → Compute → Instances → **Launch Instance***

1. **Details:** dê um nome.
2. **Source:** *Select Boot Source* = **Image**; deixe **Create New Volume = No**; clique na seta ↑ de uma imagem:
   - `ubuntu-24.04-v1.37.2` ou `ubuntu-cloud` (Ubuntu 24.04), pra trabalhar de verdade;
   - `cirros-0.6.2-x86_64-disk.img`, se só quer ver uma VM subir (bem pequena).
3. **Flavor:** `m1.medium` (2 vCPU, 4 GB, 20 GB) ou `m1.small` (2 vCPU, 2 GB, 20 GB). Pra CirrOS, `m1-nano`.
   Flavor maior que isso dá erro de quota.
4. **Networks:** só **`evento-net`**.
5. **Configuration** (só Ubuntu): em *Customization Script*, cole e troque a senha:

   ```yaml
   #cloud-config
   password: troque-esta-senha
   chpasswd:
     expire: false
   ```

   Sem isso você não consegue entrar no Ubuntu pelo console (a imagem não tem senha padrão).
6. **Launch Instance.** Em cerca de 1 minuto o *Status* fica **Active**.

## 4. Acessar

*Instances →* clique no nome da VM → aba **Console** → **Click here to show only console**.

| Imagem | Usuário | Senha |
|---|---|---|
| Ubuntu | `ubuntu` | a do seu `#cloud-config` |
| CirrOS | `cirros` | aparece na tela de login do console |

Dentro da VM: `sudo apt update && sudo apt install …` funciona normalmente.

## 5. Problemas comuns

| Aconteceu | Faça |
|---|---|
| *Quota exceeded* ao criar | Você já tem uma VM. Apague a antiga (*Instances → Delete Instance*) e, se houver, o volume em *Volumes* |
| VM em **Error** | Apague e crie de novo, com **Create New Volume = No** |
| Não aparece *Launch Instance* | Sign Out e entre de novo pelo link `/evento` |
| Console preto | Clique dentro dele e aperte Enter; se não voltar, recarregue a página |
| Pediu login de novo | A sessão cai depois de 2 h parado (ou 10 h no total). Entre de novo |
| *"O acesso público está fechado"* | O evento está pausado. Volte no horário do evento |

## 6. Regras

- Uso acadêmico. Nada de mineração, spam, varredura de rede ou ataque a outros sistemas: a saída é pela rede da UFSCar.
- A VM dos colegas está na mesma rede. Não abra o seu *Security Group* sem motivo.
- **No fim do evento tudo é apagado** (VM, discos, projeto). Guarde o que for seu fora da VM (por exemplo, `git push`).
