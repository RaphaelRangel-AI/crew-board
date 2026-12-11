Read in English: [README.md](README.md)

# Crew Board

Um pequeno quadro no seu navegador que mostra o seu dia de quem trabalha com o Claude Code:
seus projetos com barras de progresso e marcos, o que fazer hoje e amanhã, o que andou
nos últimos dois dias e na última semana, e quais sessões e subagentes do Claude estão
trabalhando agora. Ele lê fatos sobre o seu trabalho (contagens, nomes de arquivos, horários) e os
mostra de volta. Ele nunca mostra o que você digitou nem o que o Claude respondeu.

Ele roda no seu próprio PC, em `http://127.0.0.1:8765/`. Ele só escuta no seu próprio PC, então
outros computadores não conseguem acessá-lo.

## O que ele faz

- **Um mapa ao vivo dos seus agentes.** Cada conversa e subagente do Claude Code que você lança
  ganha uma caixa no mapa do projeto. A caixa acende enquanto trabalha e mostra a etapa e a sua
  própria barra de progresso; as linhas mostram quem lançou quem.
- **Todos os projetos num relance.** O cartão de cada projeto tem as etapas, a barra de progresso e
  os marcos, o que fazer hoje e amanhã, e o que andou nos últimos dois dias e na última semana.
- **Um iniciador que planeja com você.** `/crew-board start` planeja um projeto novo, ou traz um que
  você já começou, numa conversa de verdade. Ele oferece pesquisa e decide com você quais agentes
  você quer, de qualquer tipo; só os que você aprova chegam ao quadro.
- **MAP.md, para as conversas gastarem menos tokens.** Cada projeto ganha um mapa de uma página da
  sua pasta. Cada conversa lê essa página primeiro em vez de vasculhar o projeto inteiro, então se
  acha com muito menos tokens. O escriba mantém a página curta.
- **Memória que sobrevive ao /clear.** O NOW.md e o log deixam uma conversa nova continuar exatamente
  de onde a anterior parou, a partir de um arquivo curto em vez de todo o histórico.
- **Um quadro de etapa.** Para cada etapa, uma tabelinha dos seus agentes: o que cada um faz e por quê.
- **Avisos que importam.** O quadro avisa quando roda um agente que não está no mapa, quando duas
  execuções mexem no mesmo arquivo, e quando algo espera por você.
- **Inglês e português do Brasil**, escolhido no setup.
- **Privado.** Ele lê fatos sobre o seu trabalho, nunca o que você digitou, e nada sai do seu PC.

## Do que você precisa

- Windows 10 ou 11 (o quadro em si é Python puro e roda em outros sistemas também, mas a
  instalação, a tarefa de logon e a partida sem janela foram feitas para o Windows)
- Python 3.12 ou mais novo, de https://www.python.org/downloads/ (ainda sem Python? O `setup.cmd`
  oferece instalá-lo para você com o winget, só para o seu usuário, e pergunta antes)
- Claude Code, se você quiser a visão ao vivo das suas sessões e as sugestões do planejador
- Microsoft Edge ou qualquer navegador moderno (funciona na largura de um celular também)

## Instalação

1. Baixe ou clone esta pasta onde quiser, por exemplo na sua Área de Trabalho.
2. Clique duas vezes em `setup.cmd`.

A instalação pergunta primeiro o seu idioma (inglês ou português); todas as perguntas seguintes vêm
nele. Ela explica cada passo e pergunta sim ou não antes de mudar qualquer coisa fora da sua
própria pasta `data\`:

1. Confere o seu Python. Se não encontrar nenhum, oferece instalar o Python com o winget só para
   o seu usuário, e não instala nada sem o seu sim.
2. Instala o único pacote de `requirements.txt` (PyYAML) em silêncio com o pip, que
   o baixa de pypi.org.
3. Pergunta onde estão os seus projetos (Enter
   significa a sua Área de Trabalho, também uma guardada no OneDrive, e a sua pasta pessoal). Mostra
   quantas pastas de projeto encontrou ali (elas têm um arquivo CLAUDE.md, uma pasta .git, um
   package.json ou parecido), lista as pastas sem nenhum deles para você poder incluí-las também, e
   grava a sua lista de projetos na sua pasta privada `data\`. Edite `data\projects.yaml` quando
   quiser depois.
4. Pergunta se o planejador pode usar o seu plano do Claude (veja abaixo; apertar Enter significa
   sim; se ninguém responder, por exemplo quando a entrada está fechada, a resposta é não), e
   grava essa resposta e o Python que abre o quadro em `data\local-settings.json`.
5. Mostra as entradas de hook do Claude Code para esta pasta e este Python, e as adiciona a
   `~/.claude/settings.json` se você disser sim. Antes é feita uma cópia de segurança desse arquivo.
   Se uma entrada mais antiga deste app aponta para outra pasta (você a moveu), ela é trocada.
6. Escreve uma tarefa de logon do Windows para a sua conta e a registra se você disser sim, para o
   quadro abrir sozinho 30 segundos depois que você entra no Windows.
7. Inicia o quadro e o abre.

A instalação também grava as suas respostas, as entradas de hook (`data\hook-settings.snippet.json`) e o
arquivo da tarefa de logon dentro de `data\` sem perguntar de novo; nada fora de `data\` muda
sem o seu sim.

Quer ver tudo antes? Rode `setup.cmd --dry-run`: ele mostra cada passo e não muda
nada. (`setup.cmd --yes` responde sim a todas as perguntas; serve para instalações
automáticas.)

**Para assistentes de IA (o Claude ou qualquer outro) que rodam a instalação para alguém:** mostre à
pessoa cada pergunta da instalação, palavra por palavra, e digite só a resposta que ela der. Nunca
responda por ela, e nunca use `--yes` no lugar dela.

Depois da instalação, clique duas vezes em `start\start_board.cmd` sempre que quiser o quadro. Veja
[docs/RUN.md](docs/RUN.md) para o uso do dia a dia. Algumas dicas na página dizem "Diga ao Claude ...":
isso quer dizer peça ao Claude Code num chat aberto nesta pasta (aponte para docs/RUN.md), ou edite à
mão o arquivo citado na dica.

## Começar um projeto

No passo 5 da instalação você também pode adicionar o comando `/crew-board` ao Claude Code (com
pergunta antes). Ele copia uma skill, `crew-board`, para a sua própria pasta `~/.claude/skills`; as
outras skills que você tem nunca são tocadas. Uma skill que você
já tem com o mesmo nome é mantida, nunca sobrescrita. A única exceção é a cópia anterior do próprio
`crew-board` do Crew Board (a instalação a reconhece pelo arquivo `crew-board-home.json` que gravou
dentro dela): rodar a instalação de novo a atualiza, para um Crew Board movido ou atualizado ser
encontrado de novo, e a cópia antiga é movida antes para a pasta de sobras, nunca apagada. Depois
digite `/crew-board start` em qualquer chat do Claude.

- **Tutorial ou pular.** Primeiro ele pergunta se você quer o tutorial. Na primeira vez, o tutorial
  é recomendado: o Claude explica cada coisa enquanto ela acontece, e por que as pessoas trabalham
  assim. Depois que você planejou um projeto com ele, ele oferece ir direto para o planejamento. Digite
  `skip` a qualquer momento para desligar as explicações.
- **Novo ou existente.** Logo depois das boas-vindas ele pergunta: "Começar um projeto novo, ou trazer
  um que você já começou?" Nesse momento aparece um cartão novo no quadro: "Planejando, fase 1 de 6".
- **Um projeto novo.** Ele pergunta o nome do projeto e cria a pasta do projeto sozinho, dentro da
  pasta onde o chat roda, com o nome do projeto ("Já criei a pasta do seu projeto, <nome>,
  então tudo o que conversarmos fica guardado lá."). Um nome já usado ganha um número
  ("Sunday Suppers 2"); nada do que já está lá é tocado. Quando o chat roda dentro da pasta de outro
  projeto, a pasta nova vai para a sua Área de Trabalho, para o projeto novo nunca ler o
  `CLAUDE.md` do outro; o Claude diz onde a criou.
- **Um projeto que você já começou.** Ele pergunta onde está a pasta (ou oferece a pasta onde o chat
  está). Ele nunca cria uma pasta para ele e nunca sobrescreve um arquivo: se já existe um `PLAN.md`
  lá, o plano novo ganha um nome próprio, `PLAN-<project>.md`. Depois ele oferece um leitor: "Quer que eu
  mande um leitor pelo seu projeto? Veja ele acender no quadro." No sim, exatamente um leitor
  aparece no mapa, lê o projeto inteiro até o fim e devolve um resumo curto (e diz o que não conseguiu
  ler, se houver). Então o Claude diz o que já está feito ("Você já construiu X e Y. Conto umas 4
  etapas feitas. Entendi certo?"); no seu sim essas etapas entram no plano marcadas como
  concluídas, as próximas etapas que vocês combinarem vêm depois delas, e o go começa a primeira etapa
  nova, nunca a etapa 1. No não ao leitor, nada aparece. Uma pasta que fica dentro de outro projeto
  nunca é recusada: o Claude avisa você numa linha e pergunta antes.
- **Um projeto que já está no quadro.** Abra um chat na pasta dele (ou diga o nome: o nome exato o
  abre; qualquer outra coisa, ou um sim a "Quer que eu olhe todos os projetos que você tem até
  agora?", lista os seus projetos e pergunta "Qual deles?"; ele nunca chuta). Ele
  nunca é planejado de novo e nunca volta a ser um cartão de planejamento: a etapa, o cartão e as
  funções dele ficam como estão. O Claude liga o chat a ele, lê primeiro o `CLAUDE.md`, o plano e o
  arquivo da equipe dele, diz onde ele está ("Você está na Etapa 4, um agente está trabalhando", só pelo que o
  quadro mostra), oferece o leitor e sugere próximos passos. A equipe dele fica como está; só entram
  as funções às quais você disser sim. Um projeto no quadro que ainda não tem mapa da equipe ganha um
  pequeno no seu primeiro sim: você, o chat e aquela única caixa (o leitor, um pesquisador ou uma
  função), para você vê-la acender também; o cartão, a etapa e a barra dele ficam exatamente como
  estavam. Um segundo chat, ou o mesmo chat depois de `/clear`, retoma do mesmo jeito.
- **Um nome, um cartão.** Um projeto novo com o nome de um projeto que já está no quadro para e
  pergunta antes ("É aquele projeto, ou um novo?"); dois cartões nunca dividem um nome.
- **O chat e o quadro.** Assim que o projeto tem nome, o chat em que você está fica ligado a ele,
  então os agentes dele acendem no mapa desse projeto na hora, mesmo quando você abriu o chat na
  Área de Trabalho. O Claude diz para você abrir um chat na pasta do projeto da próxima vez. O mapa
  mostra o motor do próprio chat só quando o quadro o recebe do chat; senão, não mostra nenhum.
- **Plano e pesquisa.** O Claude faz uma pergunta de cada vez até entender a sua ideia, depois
  oferece pesquisar uma parte dela (nunca à força). Você escolhe quantos pesquisadores, e o motor e o
  esforço de cada um: um motor melhor e um esforço maior dão resultados melhores, e usam
  mais do seu plano do Claude. Os seus pesquisadores aparecem no mapa do projeto e acendem enquanto
  trabalham.
- **A equipe.** Você escolhe os agentes que quiser, com os nomes que quiser: o Claude pergunta
  "Quais agentes você quer no seu quadro?" e, se você não tiver certeza, descobre junto com você
  para o seu projeto. Não há receita fixa. Nada aparece no quadro até você dizer sim: você aceita
  uma função, você ganha uma caixa. O mapa começa só com você e o próprio chat.
- **As suas próprias regras.** O Crew Board não tem regras próprias. Se você quiser regras para os
  seus agentes, escreva no `CLAUDE.md` do seu projeto, fora do bloco do Crew Board; todo chat lê esse
  arquivo.
- **Go.** Quando você diz go, o Claude grava o plano (`PLAN.md`, ou o outro nome que ele disse), a
  equipe para o quadro, e a nota curta do Crew Board do projeto no `CLAUDE.md` do seu projeto, e
  lança os agentes da primeira etapa.
- **Idioma.** Fale com ele no seu idioma ("fale comigo em português" funciona a qualquer momento); o
  plano também é escrito nele. O próprio quadro fala inglês e português: ele segue
  o idioma do seu navegador até você escolher um no seletor Idioma.
- **Próximo passo.** Diga "next step" no chat. O Claude pergunta se deve mudar ou adicionar algo
  antes, e se deve manter ou arquivar as funções que a última etapa não usou (funções arquivadas saem
  do mapa mas ficam no arquivo da equipe, com data).

| Comando | O que faz | Por que existe |
|---|---|---|
| `/crew-board start` | O começo guiado, com tutorial ou sem | Para um primeiro projeto: explica cada passo enquanto você faz |
| `/crew-board new` | Direto para "Conte sobre o seu projeto." | Para quem já fez antes |
| `/crew-board help` | Esta lista e por que cada um existe | Para você nunca precisar decorá-los |

O planejamento funciona bem no Sonnet 5.5: digite /model sonnet antes de /crew-board start. (O
começo guiado nunca troca o motor sozinho; o chat roda no que você escolheu.)

O que o começo guiado grava: na própria pasta `data\` do Crew Board, o registro do planejamento
(`data\starter.json`, que também liga o chat ao projeto pelo id da sessão do chat), a linha do seu
projeto em `data\projects.yaml`, o mapa de projetos que o hook lê (`data\project-map.json`) e o
arquivo da equipe dele em `data\teams\`. Fora dela, só na própria pasta do seu projeto: para um
projeto novo, a própria pasta (criada assim que você dá nome ao projeto, sem uma pergunta à parte,
porque um projeto novo sempre ganha uma); as descobertas dos pesquisadores numa pasta `research`
(quando você diz sim à pesquisa); o plano (quando você diz go); a nota do Crew Board do projeto no
`CLAUDE.md` (no go, e de novo quando a equipe muda); o `MAP.md` (no go, só quando a pasta não tem
um; veja "O mapa"). Na sua pasta pessoal ou na Área de Trabalho ele só cria a
pasta de um projeto novo; nunca grava um arquivo ali, e nunca troca um arquivo que está ali. Ele
encontra para você os nomes que o Windows dá à Área de Trabalho, então uma Área de Trabalho movida
para o OneDrive ou com nome no seu idioma ("Área de Trabalho") também é encontrada. Um arquivo que
não pode ser gravado nunca é pulado em silêncio: o Claude diz qual e por quê. Sem o quadro rodando,
o `/crew-board` ainda planeja com você e avisa uma vez que o quadro não está lá.

**Desinstalar.** Rode `setup.cmd --uninstall` (adicione `--dry-run` para ver antes). Ele pergunta antes
de cada parte: tira as entradas do quadro de `~/.claude/settings.json` (antes, uma cópia de
segurança), a tarefa de logon, e para o quadro. As skills, os seus projetos e esta pasta ficam onde
estão.

## O mapa

No go, o Crew Board grava o `MAP.md` na pasta do seu projeto (só quando não existe um; um que já
está lá nunca é mexido). É uma página que diz onde está cada coisa: uma linha por pasta, o que ela
guarda e o que ler ali, que o Claude preenche com você. Toda conversa lê ele primeiro, também depois
de um /clear. Quando uma tarefa termina, o Claude anota uma linha em Done com o
escriba (`tools/scribe.py`); passando de 15 linhas, as mais antigas vão para o `HISTORY.md`, e o mapa
continua com uma página. Qualquer pasta pode ganhar o seu próprio `CONTRACT.md` (o que ela guarda, o
que deve ficar), se você quiser. É uma ajuda, não uma regra: mude quando quiser.

## O que ele lê, grava e envia

O trabalho dele é ler e mostrar de volta. Nada mais.

**Lê (nunca muda):**
- O repositório git de cada projeto, pelo git: o nome do branch e os horários dos commits
  recentes (nunca as mensagens dos commits). Fora os arquivos de descrição de agentes abaixo e,
  só quando você liga o relatório diário, os arquivos de plano e de registro de cada projeto (veja
  "Relatório diário" abaixo), o quadro nunca abre mais nada numa pasta de projeto.
- Quando ele faz o rascunho da sua lista de projetos (na instalação, e com `python -B -m server.projects`):
  quais pastas existem sob as suas raízes de busca e têm uma marca (um arquivo CLAUDE.md, uma pasta
  .git, um package.json e assim por diante; ele só confere se existem). Se você escreveu
  `data\scanner-hints.yaml`, ele também lê as primeiras linhas dos arquivos Markdown que esse arquivo
  aponta como arquivos de fase, e o arquivo inteiro que ele aponta como prova de prazo. Ele nunca
  abre arquivos .txt, .env, .json ou parecidos ali, e nunca edita, move ou cria nada numa pasta de
  projeto. (O próprio quadro nunca faz isso. A única coisa que grava numa pasta de projeto é o
  comando `/crew-board`, no seu chat: veja "Grava fora de `data\`, só num chat do /crew-board"
  abaixo.)
- Os próprios arquivos de sessão do Claude Code em `~/.claude/projects`. Deles ele guarda contagens,
  horários, nomes de arquivos, nomes de modelos, nomes de ferramentas, nomes de skills, tipos de
  subagentes e descrições curtas, ids de sessão, o tamanho de cada prompt e o caminho codificado da
  pasta onde cada sessão começou (ele contém o seu nome de usuário do Windows). Ele não guarda o que
  você digitou nem o que o Claude respondeu. (`data\backfill-state.json` lembra o caminho completo de
  cada arquivo de sessão que leu e a pasta de trabalho de cada sessão; ele fica em `data\`.)
- As primeiras linhas dos seus arquivos de descrição de skills e agentes (`~/.claude/skills`,
  `~/.claude/agents` e a `.claude\agents` de cada projeto), para listá-los na equipe de cada
  projeto.
- `~/.claude/settings.json`, só para dizer se o hook está instalado.
- Só quando o relatório diário está ligado: em cada pasta de projeto (e na pasta `docs` dela) o
  arquivo de plano mais novo (`PLAN.md`, ou um arquivo .md com PLAN no nome, como `M7-PLAN.md`)
  e o arquivo de registro mais novo (um arquivo .md com LOG no nome, como `M7-LOG.md`), ou os dois
  arquivos que o arquivo da equipe do projeto aponta. Nada mais na pasta, e nunca mudados.

**Grava dentro da própria pasta `data\`:** o registro de atividade e o arquivo dele, caches e
logs (o cache do quadro, `server.log`, `hook-errors.log`, `summarizer.log`), o plano e o
estado do planejador, o relatório diário e o estado dele (`report.json`, `report-state.json`: as
linhas limpas do relatório, horários, contagens e impressões curtas das linhas já lidas, nunca
o texto que foi lido), o histórico de progresso, o mapa de projetos, as suas preferências da página
e ajustes, arquivos de trava e a porta, o pid e o token de acesso do servidor
(`cos-board.json`). Quando você aperta "Usar como próximo passo" num cartão, ele também
muda aquele projeto em `data\projects.yaml`, depois de copiar o arquivo antigo para
`data\leftovers\`. Antes de editar `schedule.yaml` ele copia esse arquivo para lá também (nada
é apagado). Os scripts de partida, a instalação e o hook
não deixam pastas `__pycache__` para trás (se você mesmo abrir o servidor, use
`python -B -m server.main`). No seu navegador, a página lembra uma escolha de exibição
(se mostra todos os agentes) no armazenamento local. A ferramenta do comando `/crew-board` grava o
registro do planejamento (`data\starter.json`: a fase do plano, o nome e a pasta do projeto, e o
id da sessão do chat que o começou, que liga esse chat ao projeto), a linha do projeto novo
em `data\projects.yaml` (o nome e a pasta, até você dizer go), o mapa de projetos que o hook
lê (`data\project-map.json`) e o arquivo da equipe dele em `data\teams\`, cada versão antiga copiada
antes para a pasta de sobras. Para mostrar o motor do chat de planejamento ela lê só as linhas desse
chat no registro de atividade acima. Um projeto trazido que já está no quadro mantém a linha, a
etapa e o cartão como estão. A equipe dele fica como está; só entram as funções às quais você disser
sim (o arquivo da equipe antigo copiado antes para a pasta de sobras); um sem arquivo da equipe ganha
um pequeno novo no seu primeiro sim, e o cartão dele fica como estava. Para dizer quem está
trabalhando num projeto assim, a ferramenta pergunta só ao quadro citado em `data\cos-board.json` (o
arquivo de informações do quadro que está rodando), só para leitura.

**Grava fora de `data\`, só num chat do /crew-board:**
- A própria pasta de um projeto novo: o começo guiado a cria quando você dá nome ao projeto, dentro da
  pasta onde o chat roda, sem uma pergunta à parte (um projeto novo sempre ganha uma pasta própria; um
  nome já usado ganha um número, nada do que já está lá é tocado). Ela nunca é criada dentro da pasta
  de outro projeto (um que está no quadro, ou um com um `CLAUDE.md`, ali ou acima), porque as regras
  daquele projeto seriam lidas pelos chats do projeto novo: então ela vai para a sua Área de Trabalho,
  e o Claude diz onde. Um projeto que você traz não ganha
  pasta nova: a pasta dele é usada, e nada nela é sobrescrito.
- No go, depois do seu sim: o plano (`PLAN.md`, ou `PLAN-<project>.md` quando já existe um `PLAN.md`
  lá) e o bloco de nota do Crew Board do projeto no `CLAUDE.md` daquela pasta (todo o resto desse
  arquivo, inclusive o bloco de outro projeto, fica como está; a versão antiga é copiada antes para a
  pasta de sobras). O bloco é reescrito quando a equipe daquele projeto muda. Os
  pesquisadores que você aceitar gravam as descobertas numa pasta `research` ali.
- No go, também o `MAP.md`, a página única do projeto, só quando aquela pasta não tem um (um que já
  está lá nunca é mexido). Quando uma tarefa termina, o escriba acrescenta uma linha à lista Done
  dele; passando de 15 linhas, as mais antigas são acrescentadas ao fim do `HISTORY.md` dali
  (criado quando não existe; um que já existe só ganha linhas no fim, nunca é reescrito).
- Nunca um arquivo na sua pasta pessoal ou na própria Área de Trabalho (só a pasta própria de um
  projeto novo é criada ali). Um arquivo que não pode ser gravado nunca é pulado em silêncio: o
  Claude diz qual e por quê.

**Grava fora de `data\`, só quando o planejador está ligado:**
- `cos-planner-run` na pasta temporária do Windows: uma pasta de partida vazia, fora desta
  pasta, que não guarda nenhum dado seu. Só o comando `claude` começa ali (para ele não
  achar instruções de projeto acima dele). Os fatos dos seus projetos entram como o prompt, a
  resposta volta direto, e o plano é gravado em `data\planner.json`. O Claude Code
  pode pôr os seus próprios arquivinhos nessa pasta de partida.
- A linha de comando do Claude Code que ele roda também pode criar uma pastinha própria em
  `~/.claude/projects` para essas rodadas (quem faz isso é o Claude Code, não este app).

**Envia pela internet:**
1. **Planejador:** fatos simples vão para o Claude (o modelo Haiku, `claude-haiku-5-5`) pela sua
   própria linha de comando do Claude Code (`claude`), em que você já está conectado. Só os
   projetos ativos são enviados (não concluídos, e com trabalho dentro do limite de descanso, 14 dias
   por padrão); projetos em descanso e concluídos ficam de fora, e qualquer frase do planejador que
   cite um deles é descartada. Para cada projeto ativo: o id, o nome, a etiqueta, a fase, o próximo
   passo, o prazo e os dias que faltam, o progresso e como foi medido, se está concluído ou em
   descanso, os títulos e as datas dos marcos, a hora da última atividade, as contagens do trabalho
   desta semana, os 5 primeiros caminhos de arquivo (relativos à pasta do projeto) editados nesta
   semana, a data de hoje, e etiquetas curtas de atividade como "2 files edited, 1 commit". Nunca o
   que você digitou nem o que o Claude respondeu. A fase, o próximo passo e os títulos dos marcos são
   palavras que você escreveu em `data\projects.yaml`. Ele usa o seu plano do Claude mais ou menos uma
   vez a cada 10 minutos parados, no máximo 24 vezes por dia. A instalação pergunta se deve ligá-lo.
   Ele fica desligado até você dizer sim (ou escrever `"planner": true` em
   `data\local-settings.json`); ponha `"planner": false` para pará-lo. As duas mudanças pedem que o
   quadro seja reiniciado.
2. **Relatório diário:** desligado até você escrever `"report": true` em `data\local-settings.json` (o
   planejador também precisa estar ligado; a instalação não o liga). Quando está ligado, ele lê só os
   arquivos Markdown de plano e de registro de cada projeto, e envia ao Claude, pela sua própria linha
   de comando do Claude Code: o nome do projeto, as linhas do registro que são novas desde o último
   relatório, a lista do plano com o que vem depois (no máximo 6000 caracteres por projeto), fatos de
   atividade (quantas sessões e rodadas de agentes desde o último relatório, e quando foi a última),
   as linhas do último relatório e, para as linhas curtas, as linhas atuais dos outros projetos. Antes
   de enviar qualquer coisa, os caminhos de arquivo são cortados para o nome do arquivo, os nomes de
   host viram "a host", chaves e outros segredos são mascarados, o seu nome de usuário do Windows vira
   "the owner", e uma linha que ainda tem um endereço de e-mail, um link, um número de telefone ou uma
   credencial fica de fora. Nunca o que você digitou nem o que o Claude respondeu. O Claude escreve uma
   linha curta por projeto (Haiku, `claude-haiku-5-5`, no máximo 24 rodadas por dia) e o relatório
   completo (Sonnet, `claude-sonnet-5-5`, no máximo 6 rodadas por dia); ponha `"report_haiku_cap"` ou
   `"report_sonnet_cap"` em qualquer número inteiro de 0 a 100 para mudar um limite.
   Só o resultado limpo é gravado, em `data\report.json`; o texto que foi enviado não é
   guardado. Ponha `"report": false` (ou deixe de fora) para pará-lo.
3. **Só na instalação, se você disser sim:** o pip baixa o PyYAML de pypi.org.

A data e a hora vêm do relógio do seu PC, não da internet.

**Mudanças feitas uma vez, só quando você diz sim na instalação:** as entradas de hook em
`~/.claude/settings.json` (antes, uma cópia de segurança), a tarefa de logon do Windows, e a skill
`crew-board` do comando `/crew-board` copiada para `~/.claude/skills` (uma skill sua com o mesmo nome
é mantida, e as suas outras skills nunca são tocadas; a cópia de
`crew-board` ganha um arquivo `crew-board-home.json` dizendo onde o Crew Board fica no seu PC).
Para desfazer a parte do quadro, rode `setup.cmd --uninstall` (adicione `--dry-run` para ver antes):
ele pergunta antes de cada parte, tira as entradas que citam `cos_hook.py` (antes, uma cópia de
segurança de `settings.json`), tira a tarefa "Crew Board logon" e para o quadro. As skills ficam onde estão; são suas, para guardar ou
mover. Faça isso antes de apagar ou mover esta pasta: o Claude Code continuaria tentando rodar um
script de hook que não existe mais. (Se você só moveu a pasta, rode `setup.cmd` de novo: ele
troca as entradas antigas e atualiza a cópia própria de `crew-board` do Crew Board.)

## Ajustes para o seu PC

Opcionais, em `data\local-settings.json` (este arquivo fica no seu PC):

```json
{
  "leftovers": "D:\\Old files\\Crew Board",
  "scan_roots": ["~/Desktop", "~", "~/Work/Clients/*"]
}
```

- `leftovers`: para onde os arquivos trocados são movidos ou copiados. O padrão é
  `data\leftovers`.
- `scan_roots`: onde a instalação e `python -B -m server.projects` procuram pastas de projeto.
  O padrão é a sua Área de Trabalho (e a do OneDrive, se você tiver) e a sua pasta pessoal. Um
  caminho que termina em `/*` também procura em cada subpasta dele. `~` quer dizer a sua pasta pessoal.
- `skip_dirs`: nomes de pastas a mais em que a busca de projetos nunca entra, por exemplo
  `["old backups"]`.
- `planner`: `true` ou `false` (a instalação pergunta; sem resposta ele fica desligado).
- `python`: o `pythonw.exe` que abre o quadro (a instalação o grava).

`data\scanner-hints.yaml` é um arquivo opcional que você pode escrever para `python -B -m server.projects`:
por projeto um `id`, `name`, `tag`, `folders`, `phase_files`, e um `deadline` que só é
usado quando um `deadline_evidence` aponta um arquivo e uma frase que existe mesmo nele.

## Licença

PolyForm Strict License 1.0.0, veja [LICENSE](LICENSE). Livre para usar (free to use); sem
mudanças e sem venda. Veja [NOTICE](NOTICE).

Feito por Raphael Rangel (Made by Raphael Rangel).
