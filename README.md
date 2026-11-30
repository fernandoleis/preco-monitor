# Monitor de preços

> **Monitoramento pausado em 30/11/2026.** O agendamento no GitHub foi removido, o job de coleta está desativado e os produtos/canais estão pausados. A tarefa `PrecoMonitorTelegram` no Windows foi desativada. O código e o histórico foram preservados para uma futura reativação.

[![Monitor de preços](https://github.com/fernandoleis/preco-monitor/actions/workflows/monitor.yml/badge.svg)](https://github.com/fernandoleis/preco-monitor/actions/workflows/monitor.yml)
[![Testes](https://github.com/fernandoleis/preco-monitor/actions/workflows/tests.yml/badge.svg)](https://github.com/fernandoleis/preco-monitor/actions/workflows/tests.yml)

Monitora produtos configuráveis em Magalu, Casas Bahia, Extra, Ponto Frio e Loja do Mecânico,
e procura promoções com cupons no Pelando e nos canais públicos do Telegram cadastrados.
Produto inicial: **WAP Extratora Spot Cleaner W3 Portátil, somente 110V/127V**.

## Como acompanhar

- [Executar/ver o monitor](https://github.com/fernandoleis/preco-monitor/actions/workflows/monitor.yml).
- [Cadastrar, pausar ou ativar produtos](https://github.com/fernandoleis/preco-monitor/actions/workflows/produtos.yml).
- [Editar configuração e preço-alvo](https://github.com/fernandoleis/preco-monitor/edit/main/config.yaml).
- [Consultar histórico](https://github.com/fernandoleis/preco-monitor/blob/main/state.json).

O workflow executa nos minutos 07, 22, 37 e 52 de cada hora, evitando o início da hora.
O GitHub pode atrasar ou descartar execuções em períodos de carga. O agendamento não é garantia de pontualidade.
Em repositórios públicos, o GitHub pode desativar o agendamento após 60 dias sem atividade.
Os commits de histórico mantêm a atividade enquanto houver execuções bem-sucedidas.

## Trocar extratora por geladeira, TV ou outro produto

Não precisa mudar o código Python. No link **Gerenciar produtos**, clique em **Run workflow** e preencha:

| Campo | Exemplo para uma geladeira (configuração ilustrativa) |
|---|---|
| acao | `cadastrar` |
| id | `geladeira-brastemp-bro85-127v` |
| nome | `Geladeira Brastemp BRO85 127V` |
| termos | `Brastemp,BRO85` |
| voltagem | `110/127` |
| preco_alvo | `3500.00` (opcional; escolha o seu limite) |
| minimo_plausivel | `1500` (descarta parcelas e leituras suspeitas) |
| urls | links de páginas de produto separados por `;` (opcional) |

Use marca e **modelo exato** nos termos. Uma busca genérica como “geladeira” mistura capacidades e modelos.
Para parar de monitorar a extratora, execute novamente com `acao=pausar` e `id=wap-w3-127v`.
Os demais campos não são necessários para pausar ou reativar. O histórico antigo permanece salvo.
O cadastro será usado no próximo horário agendado; também é possível executar **Monitor de preços** manualmente.

Cada ID tem histórico separado. Se alterar marca/modelo ou voltagem mantendo o ID no YAML,
o monitor usa uma nova chave de histórico automaticamente. Ajustes de nome ou preço-alvo não zeram o histórico.
Para editar um cadastro, use `config.yaml`; o formulário não sobrescreve IDs já existentes.

### Como funciona a busca dinâmica

`busca_automatica: true` consulta as páginas públicas de busca das lojas uma vez por dia.
Os links encontrados ficam em `state.json`; depois o monitor consulta essas páginas de produto a cada execução.
O modo manual `refazer_busca` atualiza os links imediatamente. Até duas páginas por loja são descobertas por produto.
URLs fixas podem ser cadastradas junto com a busca e continuam funcionando se a busca da loja falhar.

Busca automática é uma tentativa: as lojas podem bloquear a consulta ou exigir JavaScript.
Quando isso acontece, o log informa o bloqueio; cadastre links específicos como alternativa.
**Preços de resultados de busca não são usados para alertas.** Cada página de produto precisa confirmar
marca/modelo, voltagem, moeda BRL e estoque. Ponto Frio tem busca e URL fixa 127V; não reutilizamos seu anúncio 220V.
O cadastro de outro produto não garante que todas as lojas vendam esse produto ou permitam leitura automatizada.

## Pelando e cupons

Cada produto ativo tem `pelando: true`. A cada execução, o monitor consulta a busca pública do Pelando
pelo modelo cadastrado, verifica até oito anúncios candidatos e ignora publicações expiradas,
com mais de sete dias, de outro modelo ou sem confirmação inequívoca da voltagem aceita.
Na W3 inicial, 220V e publicações ambíguas 110V/220V são descartadas.

O alerta inclui preço anunciado, código do cupom quando disponível, condições do autor e link do Pelando.
Notifica uma vez por link e novamente se preço/cupom mudar. São avisos de descoberta de promoção,
independentes da regra de mínimo das lojas: não alteram o mínimo histórico confirmado.
O monitor não aplica cupons nem valida a elegibilidade da sua conta no carrinho.
Cupons genéricos de loja sem referência ao modelo não geram alertas do produto.
Use `pelando: false` para desligar essa fonte em um produto.

Se o Pelando bloquear o acesso ou mudar a página, o monitor registra falha e tenta na próxima execução.
Uma falha contínua de seis horas gera aviso. Uma busca reconhecida sem anúncios ativos é um resultado vazio válido.
Não há login ou solução de captcha. No teste local inicial, a busca da W3 estava acessível,
mas os resultados compatíveis exibidos estavam expirados, e não foram tratados como ofertas atuais.

## Alertas no Telegram — configuração necessária

O Bot API do Telegram usa **token de bot + chat_id**, e não um número de telefone.
O número pessoal não precisa ser colocado neste repositório público.

1. No Telegram da conta que receberá os alertas, abra o [@BotFather](https://t.me/BotFather), envie `/newbot`
   e siga a criação do bot. Guarde o token em local privado.
2. Instale Python 3.12 e as dependências abaixo. Execute `python telegram_setup.py` no computador.
   O token é solicitado sem aparecer na tela. O programa gera uma frase `/start CODIGO`;
   envie essa frase **ao seu bot**. O programa exibirá seu `TELEGRAM_CHAT_ID`.
3. Abra [Settings → Secrets and variables → Actions](https://github.com/fernandoleis/preco-monitor/settings/secrets/actions)
   e adicione os secrets `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`.
4. Em **Monitor de preços → Run workflow**, escolha `testar_telegram`. Verifique a chegada da mensagem.

Não coloque token, telefone ou chat_id no YAML, no código, em issues ou nos logs públicos.
Não use o telefone como chat_id. Bots só podem enviar para um chat autorizado após iniciar a conversa.
O helper local só seleciona o chat privado que enviou o código aleatório gerado na mesma execução.

Sem os secrets, a coleta e o histórico continuam. Os alertas elegíveis são enfileirados.
Falhas de envio são tentadas novamente nas próximas execuções; preços pendentes são descartados quando sobem
ou completam 24h, para evitar avisar uma oferta antiga. Avisos de falha de loja aguardam entrega ou recuperação.
Telegram não oferece idempotência em sendMessage: uma interrupção exatamente depois do envio e antes
da persistência pode excepcionalmente repetir uma mensagem.

## Regra de preço

- A primeira leitura válida cria a referência inicial; sem alvo/histórico informado, ela não dispara alerta de oferta.
- Avisa quando o menor preço válido das lojas **muda** e fica igual ou abaixo do menor observado.
- `preco_alvo` também dispara ao entrar em um preço igual ou abaixo do limite.
- Permanecer no mesmo preço não repete o alerta. Subir e depois retornar ao mínimo pode avisar novamente.
- `menor_preco_conhecido` permite informar um mínimo externo verificado para o **mesmo modelo e voltagem**.
  Está vazio: não usamos R$ 499 sem confirmar a variante e a origem histórica.
- Frete, cupons no carrinho/app, descontos condicionais e benefícios de conta não entram na comparação.
  O preço de JSON-LD pode ser a modalidade padrão da loja e diferir do Pix exibido ao visitante.
- Uma loja com falha contínua de leitura por pelo menos **6 horas de tempo decorrido** gera um aviso,
  mesmo que o cron atrase. Uma recuperação permite avisar uma nova sequência de falhas.

O extrator rejeita 220V para a W3 cadastrada, variantes ambíguas, usados, ofertas sem estoque,
preços não finitos e valores abaixo do mínimo plausível. Não usa ofertas agregadas que possam misturar variantes.
No GitHub, um navegador Chromium padrão tenta carregar páginas que não responderam à consulta HTTP.
Não utiliza login, proxies, disfarce de navegador nem resolução de captcha; um bloqueio persistente permanece como falha.
Para ativar também localmente: `python -m playwright install chromium --only-shell` e defina `MONITOR_BROWSER=1`.
Quando uma loja não publica JSON-LD confiável, é possível configurar `seletor` e `seletor_estoque` juntos,
delimitando o preço total e a disponibilidade do produto principal. Não há tentativa de resolver captchas.

## Testar localmente

```text
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python monitor.py --check
python monitor.py --check --discover
python monitor.py --check --product wap-w3-127v
```

`--check` não grava arquivos nem envia alertas. Retorna código 2 se nenhum preço válido for encontrado.
Uma execução normal salva falhas e histórico mesmo quando todas as lojas falham; veja o resumo de cada run
para distinguir execução concluída de coleta bem-sucedida.

## Validação inicial

Na consulta local inicial de 27/11/2026, a Loja do Mecânico respondeu com HTTP 200 e oferta BRL em estoque
para WAP W3 110V. Em consultas posteriores passou a redirecionar para validação de bot, recusada pelo monitor.
Magalu, Casas Bahia, Extra e Ponto Frio bloquearam as consultas diretas com HTTP 403.
O servidor do GitHub pode apresentar resultado diferente. O resumo das execuções mostra as leituras reais;
o monitor não inventa preços para as lojas bloqueadas.

Na execução de validação do GitHub com Chromium em 27/11/2026 às 16:35 (Brasília),
a Loja do Mecânico retornou **R$ 809,90**, salvo como primeira referência observada.
Magalu, Casas Bahia, Extra, Ponto e Pelando continuaram indisponíveis a partir do servidor.
O monitor está agendado, mas a cobertura inicial é parcial; uma execução verde significa que o programa rodou
e persistiu os resultados, não que todas as fontes foram lidas. Os 25 testes de regras passaram no GitHub.
O Telegram foi configurado no bot [@fernandoleis_preco_monitor_bot](https://t.me/fernandoleis_preco_monitor_bot).
Os dois secrets estão cadastrados no GitHub. Em 27/11/2026 às 16:56 (Brasília),
a mensagem de teste foi entregue e conferida na conversa do bot.
[Execução de teste de entrega](https://github.com/fernandoleis/preco-monitor/actions/runs/46059987733).
Nenhum token, telefone ou identificador do chat faz parte dos arquivos do projeto.

## Ofertas do Telegram

Os 11 canais públicos cadastrados em `telegram_publico.canais` são consultados pelo GitHub a cada execução.
O filtro usa `telegram_busca` (ou o último termo obrigatório do produto), confirma todos os termos do modelo
e exige a voltagem do cadastro no texto. Ofertas sem voltagem ou com 220V junto de 127V são descartadas.
Não é preciso entrar nos canais para ler uma prévia pública. Canais sem prévia pública ficam indisponíveis
nesse coletor; `@promocarrinho` não forneceu uma prévia reconhecida na validação local.

Mensagens de até 24h podem gerar avisos de **preço anunciado**, com cupom, condições e link da publicação.
Esses preços não alteram o menor preço confirmado nas lojas. Parcelas, frete e valor de desconto não são
tratados como preço total. A mesma combinação de produto, preço e cupom é deduplicada entre canais por 24h.
A disponibilidade e a aplicação do cupom ainda precisam ser conferidas no carrinho.

### Grupos e canais da sua conta — leitor local Windows

Um bot não herda os grupos da sua conta. O leitor opcional `telegram_local.py` usa uma sessão própria
da API do Telegram, autorizada por QR code. Ele enumera os grupos/canais da conta, incluindo arquivados,
e pesquisa apenas os modelos ativos nas últimas 24h; não pesquisa conversas individuais.
Também tenta os 11 canais listados, sem entrar automaticamente neles.

```text
python -m pip install -r requirements-local.txt
python telegram_local.py --setup
python telegram_local.py --setup --code-login
python telegram_local.py --sync-config
```

O formulário abre em `http://127.0.0.1:8768/`. Preencha API ID/hash de `my.telegram.org`, token do bot
e o chat ID privado. No celular, use **Configurações → Dispositivos → Conectar dispositivo**.
Se houver senha de duas etapas, digite-a somente no formulário local; ela não é salva.
Se o QR code expirar, use `--setup --code-login`: o telefone e o código recebido no aplicativo
são digitados somente no formulário local. Não são salvos nos arquivos do projeto.

Credenciais, sessão e estado dos grupos são cifrados com DPAPI para o usuário atual do Windows,
na pasta `runtime/` (ou `--private-dir`). Nunca copie essa pasta para o repositório ou para o ZIP.
A sessão permite acesso à conta: ela fica apenas neste computador e pode ser revogada em Dispositivos.
Nenhum conteúdo de grupo privado é enviado ao GitHub. Alertas correspondentes são enviados ao seu bot.

`--sync-config` lê a configuração pública atual do repositório, permitindo trocar o produto no formulário
**Gerenciar produtos** sem mudar o leitor local. Configure o Agendador de Tarefas do Windows para executar
esse comando a cada 15 minutos, sem sobrepor execuções. O helper `install_local_task.ps1`
registra a tarefa `PrecoMonitorTelegram` para o usuário conectado, sem senha e sem privilégios de administrador.
O computador precisa estar ligado e conectado, com esse usuário logado.
Limites de requisição do Telegram são respeitados e adiam novas tentativas. Fontes sem permissão ficam
registradas como indisponíveis. O estado local consulta as ofertas públicas já vistas para reduzir repetição;
uma coleta pública simultânea pode excepcionalmente produzir o mesmo aviso nos dois coletores.

## Referências

- [Telegram Bot API — sendMessage](https://core.telegram.org/bots/api#sendmessage)
- [Aplicativo da API do Telegram](https://core.telegram.org/api/obtaining_api_id)
- [Telethon — sessões e proteção da chave de autorização](https://docs.telethon.dev/en/stable/concepts/sessions.html)
- [GitHub Actions — schedule](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
