# SOC Flow

Simulação de um centro de triagem de e-commerce (SOC), do caminhão que encosta na doca até o pacote
entregue no last mile hub, com os 26 KPIs pelos quais uma operação dessas é cobrada.

Trabalho num SOC e queria um projeto que mostrasse o dia a dia de verdade: pacote PP passando no sorter,
geladeira indo para a linha de bulk, caixa amassada parando na EHA, carreta saindo meio vazia, turno da
noite segurando o pico do line haul com metade do time. Nenhum dado aqui é de empresa real. Tudo é
gerado por um simulador com regras e taxas calibradas para ficar plausível.

![Visão da operação](docs/img/visao-claro.png)

## O que tem no repositório

| Pasta | O que faz |
| --- | --- |
| `generator/` | Simulador em Python. Gera caminhões, pacotes, bipagens, avarias, viagens, quadro de pessoal e rituais de segurança num SQLite. |
| `dbt/` | Transforma o SQLite em staging, intermediate e marts com dbt + DuckDB. 79 testes e contratos. |
| `automation/` | Alertas de backlog, SLA, KPI crítico e EHA parada, enviados para Slack ou Discord. |
| `app/` | App operacional em Node (Express): recebimento, indução, triagem, carregamento, EHA, segurança e o agente de IA. |
| `dashboard/` | Dashboard executivo em Plotly Dash. Lê só os marts validados. |
| `mcp_server/` | Servidor MCP que expõe as métricas para qualquer cliente de IA, sem SQL livre. |
| `evals/` | Gabarito escrito à mão para medir a classificação de EHA. |
| `tests/` | Testes Python. Os testes do app ficam em `app/test/`. |
| `.github/workflows/` | CI em todo push e o pipeline de hora em hora. |

## Como rodar

Precisa de Python 3.12 e Node 22.13 ou mais novo (o app usa o `node:sqlite` nativo).

```bash
python -m venv .venv
.venv/Scripts/activate            # no Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
npm install --prefix app

cp .env.example .env              # a chave do Gemini é opcional; sem ela a IA fica desligada
python scripts/run_pipeline.py    # gera 14 dias, roda o dbt e avalia os alertas (~2 min)
```

Depois, cada parte sobe sozinha:

```bash
python dashboard/app.py           # dashboard em http://localhost:8050
npm start --prefix app            # app operacional em http://localhost:3000
python mcp_server/server.py       # servidor MCP via stdio
```

O dashboard aceita link direto para uma aba e um tema, útil para deixar numa TV da operação:
`http://localhost:8050/?tab=farol&tema=escuro`. As abas são `visao`, `farol`, `turnos`, `frota` e `tabela`.

Para repetir sempre o mesmo retrato, fixe o instante: `python scripts/run_pipeline.py --now "2026-12-09 10:00"`.

## Como os dados andam

```text
generator ──► data/soc.db (operacional) ◄── app Node (bipagens, EHA, rituais)
                    │
                    ▼
               dbt build  ── testes falharam? para aqui, nada é publicado
                    │
                    ▼
        mart_* publicados de volta no soc.db
          │            │              │
          ▼            ▼              ▼
     dashboard     alertas       MCP / agente
```

O ponto central é a publicação. O dbt roda no DuckDB lendo o SQLite, e um hook no fim do `dbt build`
copia os marts de volta para o SQLite **só se nenhum teste falhou**. Dashboard, alertas e agente leem
apenas essas tabelas `mart_*`. Se um teste quebrar, eles continuam mostrando a última versão boa em vez
de um número errado.

## Os KPIs

São os 26 indicadores do farol da operação, em sete pilares: pessoas, produtividade, pátio e travessia,
janelas e backlog, frota, qualidade e segurança. A definição de cada um, a data de referência e a meta
estão em [docs/kpis.md](docs/kpis.md), gerado a partir do seed do dbt.

Algumas definições que mudam o resultado e por isso ficaram explícitas no código:

- **Dia operacional começa às 6h.** Um pacote bipado às 3h de terça conta no T3 de segunda.
  Turnos: T1 das 6h às 14h, T2 das 14h às 22h, T3 das 22h às 6h.
- **Packed** é a primeira triagem (TRIADO ou RETRIADO). **Backlog** é tudo que foi recebido e ainda
  não teve packed, incluindo o que está parado na EHA.
- **% Backlog Inbounded** exclui a janela de domingo 6h a segunda 6h, como no farol real.
- **CPT on Time por turno** é medido pela coorte de recebimento. Pacote com CPT já vencido e ainda sem
  expedição conta como falha, para os dias recentes não parecerem melhores do que são.
- **Só dias fechados entram no farol.** O primeiro dia da simulação (sem backlog herdado) e o dia
  corrente (turnos ainda abertos) ficam de fora.

## A parte de IA

O LLM é o Gemini, chamado por REST sem SDK (`app/src/llm/gemini.js`). Ele aparece em três lugares.

**Classificação de casos da EHA.** O operador descreve o problema em texto livre ("caixa chegou
amassada na doca, fita rompida, produto ok") e o sistema decide etapa, tipo de dano, de quem é a
responsabilidade e o destino do pacote. A decisão passa por camadas:

1. Regras em regex dão uma primeira leitura e servem de checagem cruzada.
2. O modelo responde três vezes com temperaturas diferentes e vale o voto da maioria.
3. Cada evidência citada pelo modelo precisa existir literalmente na descrição. Se não existe, é invenção.
4. Combinações que a política não permite (culpa do seller numa avaria de esteira, por exemplo) são
   corrigidas de forma determinística e o ajuste fica registrado.
5. O caso só fecha sozinho com confiança de pelo menos 0,85, sem violação, sem severidade crítica e com
   indenização até R$ 2.500. Fora disso vai para revisão humana.

**Agente da operação.** Responde perguntas e executa ações pelo app usando ferramentas, nunca SQL. O
harness em `app/src/agent/harness.js` limita passos e tokens, valida argumentos, separa ferramentas de
leitura e de escrita (com `AGENT_AUTONOMY=ASSISTIDO` ele só propõe as escritas, não executa), tem
orçamento de 25 escritas por execução e confere se cada número da resposta final
veio de alguma ferramenta. Se aparecer número sem fonte, o agente tem uma chance de corrigir. Tudo fica
gravado em `agent_runs` e `agent_steps`, visível na aba Auditoria do app.

**Autopiloto.** A cada 15 minutos (ou pelo pipeline horário), classifica os casos novos da EHA, dispara
os alertas e escreve um resumo curto do turno.

**Servidor MCP.** `mcp_server/` expõe dez ferramentas somente leitura sobre os marts publicados:
scorecard, série de um KPI, comparação de turnos, EHA, rotas, sellers, backlog, acurácia da IA e
frescor dos dados. A conexão abre o SQLite em modo leitura e os argumentos são validados contra listas
fechadas, então não existe caminho para consulta arbitrária.

Para usar no Claude Desktop, Claude Code ou outro cliente MCP:

```json
{ "mcpServers": { "soc-metrics": { "command": ".venv/Scripts/python.exe", "args": ["mcp_server/server.py"] } } }
```

## Testes e números atuais

| O quê | Resultado |
| --- | --- |
| Testes Python (`pytest`) | 72 passando |
| Testes do app (`npm test --prefix app`) | 27 passando |
| `dbt build` (modelos, testes e contratos) | 79 de 79 |
| Classificação de EHA só com regras, 400 casos simulados | responsabilidade 99,8%, todos os campos 97,5% |
| Classificação de EHA só com regras, 28 casos escritos à mão | responsabilidade 92,9%, todos os campos 60,7% |

A diferença entre as duas últimas linhas é esperada. Os casos simulados saem dos mesmos moldes de texto
que as regras conhecem; os escritos à mão usam o jeito como as pessoas realmente descrevem um problema.
É nesse segundo grupo que o modelo deveria fazer diferença, e o eval existe para provar isso:

```bash
npm run eval --prefix app             # regras + Gemini no gabarito (precisa de GEMINI_API_KEY)
npm run eval:offline --prefix app     # só regras, roda no CI
```

As regras de tamanho, turno e CPT existem em Python e em JavaScript. Os dois lados rodam os mesmos casos
de `config/rules_test_cases.json`, então se um divergir do outro algum teste quebra.

## Decisões que valeram a pena

- **SQLite + DuckDB em vez de um warehouse.** Roda em qualquer máquina sem conta em nuvem. O
  `profiles.yml` já tem um target BigQuery para quem quiser levar o mesmo projeto para lá.
- **Os nomes de sellers, operadores e produtos passam por auditoria.** Sem repetição, sem placeholder
  (AAA, Teste, Loja 1) e sem marca real. Parte do catálogo foi gerada pelo Gemini; quando a cota gratuita
  acabou, o restante foi escrito durante o desenvolvimento. Tudo passa pela mesma auditoria, coberta por
  teste.
- **O gerador nunca apaga o que veio do app.** Regenerar os dados substitui só o que é simulado; caso de
  EHA classificado pela IA e checklist de segurança lançado por um líder ficam.
- **Dashboard calibrado contra a realidade, não contra a meta.** A primeira versão tinha quase tudo
  vermelho. Investigando, eram dois bugs (dias parciais contando como fechados e a linha de bulk com
  capacidade menor que a demanda, acumulando fila por 14 dias), não uma operação ruim.

## Limites conhecidos

- O eval com o Gemini depende de cota da API e não roda no CI. Os números da tabela acima são só das regras.
- O pipeline do GitHub Actions não guarda estado entre execuções: cada rodada regenera os 14 dias e o
  banco fica como artefato por 7 dias.
- As taxas do simulador são plausíveis, não medidas. Servem para os KPIs se comportarem como numa
  operação real (o T3 mais enxuto produz mais por pessoa e erra mais), não para estimar uma operação
  específica.
- O app Node não tem autenticação. É para rodar local.

## Telas

| | |
| --- | --- |
| ![Farol](docs/img/farol-claro.png) | ![Turnos](docs/img/turnos-claro.png) |
| ![Visão no tema escuro](docs/img/visao-escuro.png) | |
