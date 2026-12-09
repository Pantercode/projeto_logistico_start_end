# Os 26 KPIs

Gerado a partir de `dbt/seeds/kpi_catalog.csv`, que é a fonte usada pelo dbt para calcular o farol.
Se mudar uma meta, mude no CSV e rode `python scripts/docs_kpis.py` para refazer esta página.

Direção: **↑** quanto maior melhor, **↓** quanto menor melhor, **—** só acompanhamento (sem meta).

## Pessoas & Presença

| KPI | Como é calculado | Data de referência | Meta |
|---|---|---|---|
| Fixed HC (`fixed_hc`) | Total de profissionais fixos contratados no dia | Data de calendário | — |
| % Daily Workers (`daily_workers_pct`) | Diaristas / total de HCs aptos (fixos aptos + diaristas) | Data de calendário | ↓ 15 % |
| % Absenteeism (presença ativa) (`absenteeism_pct`) | HCs trabalhando / HCs aptos — 95% = 95% do time com a bota no chão | Data de calendário | ↑ 95 % |
| % Turnover (`turnover_pct`) | Desligados / (fixos + desligados) | Data de calendário | ↓ 0.3 % |

## Pulso & Produtividade

| KPI | Como é calculado | Data de referência | Meta |
|---|---|---|---|
| Processed ADO (`processed_ado`) | Contagem de ordens com bipe de packed por data do turno (T3 22h-06h pertence ao dia em que começou) | Cutoff date (data do turno) | — |
| Packed Productivity (`packed_productivity`) | Ordens com bipe de packed / HCs operantes (fixos presentes + diaristas) | Data de calendário | ↑ 40 ordens/HC |

## Pátio & Travessia

| KPI | Como é calculado | Data de referência | Meta |
|---|---|---|---|
| Average Waiting Time (`avg_waiting_time_min`) | Tempo médio do check-in do veículo na portaria até o início da descarga na doca | Data de calendário | ↓ 45 min |
| Lead Time Received to Packed (`lt_received_to_packed_h`) | Primeiro bipe de received até o último bipe de packed | Data do processamento do pacote | ↓ 4 h |
| Lead Time Arrived to Packed — LH (FMH + Intersoc) (`lt_arrived_to_packed_lh_h`) | Check-in da carreta LH no SOC até o último bipe de packed | Data do processamento do pacote | ↓ 6 h |
| Lead Time Arrived to Packed — FM Seller PUDO (`lt_arrived_to_packed_fm_h`) | Check-in da van FM/PUDO no SOC até o último bipe de packed | Data do processamento do pacote | ↓ 3 h |
| Lead Time Received to Handover (`lt_received_to_handover_h`) | Primeiro bipe de received até o último bipe de handover ao motorista | Data do processamento do pacote | ↓ 16 h |

## Janelas Fila & Backlog

| KPI | Como é calculado | Data de referência | Meta |
|---|---|---|---|
| Packed on time (`packed_on_time_pct`) | Pacotes com packed antes do corte de doca do CPT / total de ordens | Data de packed | ↑ 97 % |
| CPT on Time (`cpt_on_time_pct`) | Ordens expedidas na viagem do CPT prometido / total de ordens expedidas | Data de calendário | ↑ 95 % |
| % FIFO Broken (`fifo_broken_pct`) | TOs expedidas depois de uma TO mais nova da mesma rota / total de TOs expedidas | Data de calendário | ↓ 3 % |
| % Backlog Inbounded (`backlog_inbounded_pct`) | Backlog no fim do dia / volume de entrada (exclui dom 6h a seg 6h) | Data de calendário | ↓ 10 % |
| % Backlog Outbounded (`backlog_outbounded_pct`) | Backlog no fim do dia / volume de saída | Data de calendário | ↓ 10 % |

## Frota & Ocupação

| KPI | Como é calculado | Data de referência | Meta |
|---|---|---|---|
| SPR (Shipment per Route) (`spr`) | Média de ordens transportadas por viagem | Data de calendário | — |
| OPR (Occupation per Route) (`opr_pct`) | Cubagem carregada / capacidade dos veículos alocados | D-1 | ↑ 75 % |
| LMH Cap Fulfillment (2h packed) (`lmh_cap_fulfillment_pct`) | Pacotes entregues ao LMH / cap diário do LMH (comparado à semana anterior) | W-1 | ↑ 95 % |
| Share of Parcels (Bulky) (`share_bulky_pct`) | % de ordens indicadas pelo seller como Bulky (ver mart_share_of_parcels para PP/P/M/G) | D-1 | — |

## Qualidade Perdas & Desvios

| KPI | Como é calculado | Data de referência | Meta |
|---|---|---|---|
| Total Loss & Loss Rate (`loss_rate_pct`) | Pacotes baixados como perda (extravio) / total recebido no período | Data da baixa do loss | ↓ 0.03 % |
| Total Damaged & Damaged Rate (`damaged_rate_pct`) | Pacotes baixados como damaged/disposed / total recebido no período | Data da baixa do damaged | ↓ 0.3 % |
| % Mis-routing (`misrouting_pct`) | Pacotes que chegaram na estação errada / total enviado | Data de chegada errônea | ↓ 0.2 % |
| % Mis-scanning (SoC>LMH) (`misscanning_pct`) | Pacotes recebidos no LMH sem bipe lh_transporting / total enviado | Data de recebimento do LMH | ↓ 0.3 % |

## Segurança

| KPI | Como é calculado | Data de referência | Meta |
|---|---|---|---|
| LTIR (Loss-Time Injury Rate) (`ltir`) | Acidentes com afastamento x 1.000.000 / horas-homem trabalhadas (HHT) | Data de calendário | ↓ 0 taxa |
| SPI (Safety Performance Indicator) (`spi_pct`) | Rituais realizados / planejados (DSSMA + Ginástica Laboral + OPA + Safety Walk) | Data de calendário | ↑ 95 % |
