-- =====================================================================
-- SOC Flow — schema operacional (OLTP) do centro de triagem
-- Banco: SQLite (arquivo data/soc.db). Usado pelo app Node (node:sqlite),
-- pelo gerador Python (sqlite3) e lido pelo dbt-duckdb (extensão sqlite).
-- Todos os timestamps são texto ISO-8601 em horário local do CD.
-- =====================================================================

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------
-- Cadastros
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sellers (
    seller_id        TEXT PRIMARY KEY,
    seller_name      TEXT NOT NULL,
    state            TEXT NOT NULL,
    tier             TEXT NOT NULL CHECK (tier IN ('BRONZE','PRATA','OURO','OFICIAL')),
    packaging_score  REAL NOT NULL DEFAULT 0.9   -- 0..1, qualidade histórica da embalagem
);

CREATE TABLE IF NOT EXISTS routes (
    route_id         TEXT PRIMARY KEY,
    route_name       TEXT NOT NULL,
    destination_hub  TEXT NOT NULL,
    dock             TEXT NOT NULL,
    cutoff_time      TEXT NOT NULL,              -- HH:MM = CPT (Critical Pull Time) da rota
    vehicle_type     TEXT NOT NULL CHECK (vehicle_type IN ('VAN','TRUCK_3_4','TOCO','CARRETA')),
    daily_cap        INTEGER                     -- capacidade diária do LMH/hub (LMH Cap Fulfillment)
);

CREATE TABLE IF NOT EXISTS operators (
    operator_id      TEXT PRIMARY KEY,
    operator_name    TEXT NOT NULL,
    shift            TEXT NOT NULL CHECK (shift IN ('T1','T2','T3')),
    role             TEXT NOT NULL CHECK (role IN ('INBOUND','INDUCAO','TRIAGEM','OUTBOUND','EHA','LIDER')),
    hired_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conveyors (
    conveyor_id      TEXT PRIMARY KEY,
    conveyor_name    TEXT NOT NULL,
    size_classes     TEXT NOT NULL,              -- lista separada por vírgula: PP,P
    capacity_per_hour INTEGER NOT NULL
);

-- ---------------------------------------------------------------------
-- Pacotes e eventos
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS packages (
    package_id            TEXT PRIMARY KEY,
    tracking_code         TEXT NOT NULL UNIQUE,
    seller_id             TEXT NOT NULL REFERENCES sellers(seller_id),
    route_id              TEXT NOT NULL REFERENCES routes(route_id),
    size_class            TEXT NOT NULL CHECK (size_class IN ('PP','P','M','G','BULK')),
    weight_kg             REAL NOT NULL CHECK (weight_kg > 0),
    length_cm             REAL NOT NULL CHECK (length_cm > 0),
    width_cm              REAL NOT NULL CHECK (width_cm > 0),
    height_cm             REAL NOT NULL CHECK (height_cm > 0),
    declared_value        REAL NOT NULL DEFAULT 0,
    category              TEXT NOT NULL,
    product_name          TEXT NOT NULL,
    seller_declared_size  TEXT,                     -- tamanho indicado pelo seller (Share of Parcels)
    inbound_truck_id      TEXT,                     -- veículo que trouxe o pacote (LH ou FM PUDO)
    arrived_at            TEXT,                     -- check-in do veículo no SOC
    is_fragile            INTEGER NOT NULL DEFAULT 0,
    received_at           TEXT NOT NULL,
    promised_dispatch_at  TEXT NOT NULL,
    status                TEXT NOT NULL CHECK (status IN
                           ('RECEBIDO','INDUZIDO','TRIADO','EM_EHA','EXPEDIDO','DEVOLVIDO','DESCARTADO')),
    current_station       TEXT,
    updated_at            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_packages_status   ON packages(status);
CREATE INDEX IF NOT EXISTS ix_packages_received ON packages(received_at);
CREATE INDEX IF NOT EXISTS ix_packages_route    ON packages(route_id);

CREATE TABLE IF NOT EXISTS package_events (
    event_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    package_id    TEXT NOT NULL REFERENCES packages(package_id),
    event_type    TEXT NOT NULL CHECK (event_type IN (
                    'INBOUND_RECEBIDO','INDUZIDO_ESTEIRA','TRIADO','MISSORT_DETECTADO','RETRIADO',
                    'AVARIA_REPORTADA','EHA_ENTRADA','EHA_SAIDA','OUTBOUND_CARREGADO','EXPEDIDO',
                    'DEVOLVIDO_SELLER','DESCARTADO')),
    station       TEXT NOT NULL,
    conveyor_id   TEXT REFERENCES conveyors(conveyor_id),
    operator_id   TEXT REFERENCES operators(operator_id),
    shift         TEXT NOT NULL CHECK (shift IN ('T1','T2','T3')),
    event_at      TEXT NOT NULL,
    notes         TEXT
);
CREATE INDEX IF NOT EXISTS ix_events_pkg  ON package_events(package_id);
CREATE INDEX IF NOT EXISTS ix_events_type ON package_events(event_type, event_at);

-- ---------------------------------------------------------------------
-- EHA — Exception Handling Area (tratativas / avarias)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS eha_cases (
    case_id          TEXT PRIMARY KEY,
    package_id       TEXT NOT NULL REFERENCES packages(package_id),
    opened_at        TEXT NOT NULL,
    opened_by        TEXT NOT NULL,                 -- operator_id ou 'AGENTE_IA'
    reason           TEXT NOT NULL CHECK (reason IN (
                       'AVARIA','ETIQUETA_ILEGIVEL','MISSORT','DIVERGENCIA_PESO',
                       'EMBALAGEM_INADEQUADA','EXTRAVIO','SEM_ROTA')),
    process_stage    TEXT CHECK (process_stage IN (
                       'FIRST_MILE','INBOUND','INDUCAO','ESTEIRA','OUTBOUND','DOCA','INDETERMINADO')),
    damage_type      TEXT CHECK (damage_type IN (
                       'QUEBRA','AMASSADO','RASGADO','MOLHADO','VAZAMENTO','VIOLACAO','NENHUM')),
    responsibility   TEXT CHECK (responsibility IN (
                       'OPERACAO','SELLER','TRANSPORTADORA','INDETERMINADO')),
    resolution       TEXT CHECK (resolution IN (
                       'REEMBALAR_E_SEGUIR','REETIQUETAR','RETRIAR','DEVOLVER_SELLER',
                       'DESCARTE','INDENIZAR','AGUARDANDO_ANALISE')),
    severity         TEXT CHECK (severity IN ('BAIXA','MEDIA','ALTA','CRITICA')),
    description      TEXT NOT NULL,
    photo_path       TEXT,
    status           TEXT NOT NULL CHECK (status IN ('ABERTO','EM_ANALISE','AGUARDANDO_HUMANO','RESOLVIDO')),
    classified_by    TEXT CHECK (classified_by IN ('IA','HUMANO','IA_REVISADO','REGRAS')),
    ai_confidence    REAL,
    ai_payload       TEXT,                           -- JSON completo da classificação/raciocínio
    cost_estimate    REAL,
    closed_at        TEXT,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_eha_status ON eha_cases(status);
CREATE INDEX IF NOT EXISTS ix_eha_pkg    ON eha_cases(package_id);

-- Gabarito escondido dos casos simulados: o agente NUNCA lê esta tabela.
-- Serve para medir a acurácia real da IA nos casos abertos (harness de avaliação).
CREATE TABLE IF NOT EXISTS eha_ground_truth (
    case_id          TEXT PRIMARY KEY REFERENCES eha_cases(case_id),
    process_stage    TEXT NOT NULL,
    damage_type      TEXT NOT NULL,
    responsibility   TEXT NOT NULL,
    resolution       TEXT NOT NULL
);

-- ---------------------------------------------------------------------
-- Expedição (viagens por doca)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dock_trips (
    trip_id              TEXT PRIMARY KEY,
    route_id             TEXT NOT NULL REFERENCES routes(route_id),
    dock                 TEXT NOT NULL,
    scheduled_departure  TEXT NOT NULL,
    actual_departure     TEXT,
    packages_loaded      INTEGER NOT NULL DEFAULT 0,
    status               TEXT NOT NULL CHECK (status IN ('ABERTA','CARREGANDO','EXPEDIDA','CANCELADA')),
    vehicle_type         TEXT,
    vehicles             INTEGER,                    -- veículos alocados na viagem
    capacity_m3          REAL,                       -- capacidade total alocada
    loaded_m3            REAL,                       -- cubagem carregada (OPR)
    loaded_kg            REAL
);

CREATE TABLE IF NOT EXISTS trip_packages (
    trip_id     TEXT NOT NULL REFERENCES dock_trips(trip_id),
    package_id  TEXT NOT NULL REFERENCES packages(package_id),
    loaded_at   TEXT NOT NULL,
    PRIMARY KEY (trip_id, package_id)
);

-- ---------------------------------------------------------------------
-- Pátio / inbound: veículos que chegam (LH = carreta longa distância, FM = van PUDO)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS inbound_trucks (
    truck_id        TEXT PRIMARY KEY,
    origin_type     TEXT NOT NULL CHECK (origin_type IN ('LH_FMH','LH_INTERSOC','FM_PUDO')),
    origin_name     TEXT NOT NULL,
    vehicle_type    TEXT NOT NULL,
    checkin_at      TEXT NOT NULL,                  -- portaria
    dock_start_at   TEXT,                           -- encostou na doca / início da descarga
    unload_end_at   TEXT,                           -- fim da descarga
    packages_count  INTEGER NOT NULL DEFAULT 0
);

-- Confirmação de recebimento no destino (LMH / hub). Base de Mis-routing e Mis-scanning.
CREATE TABLE IF NOT EXISTS lmh_receipts (
    package_id          TEXT PRIMARY KEY REFERENCES packages(package_id),
    trip_id             TEXT,
    expected_station    TEXT NOT NULL,
    received_station    TEXT NOT NULL,
    received_at         TEXT NOT NULL,
    had_transport_scan  INTEGER NOT NULL,           -- 0 = saiu sem bipe lh_transporting (fantasma digital)
    wrong_station       INTEGER NOT NULL            -- 1 = chegou na estação errada (misroute)
);

-- ---------------------------------------------------------------------
-- Pessoas & presença (por data do turno)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS workforce_daily (
    shift_date      TEXT NOT NULL,
    shift           TEXT NOT NULL CHECK (shift IN ('T1','T2','T3')),
    fixed_hc        INTEGER NOT NULL,               -- fixos contratados
    hc_aptos        INTEGER NOT NULL,               -- fixos aptos (exclui afastados/férias)
    hc_present      INTEGER NOT NULL,               -- fixos com a bota no chão
    daily_workers   INTEGER NOT NULL,               -- diaristas
    terminations    INTEGER NOT NULL,               -- desligados no dia
    PRIMARY KEY (shift_date, shift)
);

-- ---------------------------------------------------------------------
-- Segurança (SPI e LTIR) — checklist preenchido no app (substitui o AppSheet)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS safety_rituals (
    shift_date   TEXT NOT NULL,
    shift        TEXT NOT NULL CHECK (shift IN ('T1','T2','T3')),
    ritual       TEXT NOT NULL CHECK (ritual IN ('DSSMA','GINASTICA_LABORAL','OPA','SAFETY_WALK')),
    planned      INTEGER NOT NULL DEFAULT 1,
    done         INTEGER NOT NULL DEFAULT 0,
    participants INTEGER,
    recorded_by  TEXT,
    notes        TEXT,
    source       TEXT DEFAULT 'APP',   -- 'SIM' (gerador, substituível) | 'APP' (lançado pelo líder, preservado)
    PRIMARY KEY (shift_date, shift, ritual)
);

CREATE TABLE IF NOT EXISTS safety_incidents (
    incident_id   TEXT PRIMARY KEY,
    occurred_at   TEXT NOT NULL,
    shift         TEXT NOT NULL CHECK (shift IN ('T1','T2','T3')),
    area          TEXT NOT NULL,
    incident_type TEXT NOT NULL CHECK (incident_type IN ('QUASE_ACIDENTE','SEM_AFASTAMENTO','COM_AFASTAMENTO')),
    days_lost     INTEGER NOT NULL DEFAULT 0,
    description   TEXT NOT NULL
);

-- ---------------------------------------------------------------------
-- Automação, alertas e trilha de auditoria do agente de IA
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS alerts (
    alert_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at   TEXT NOT NULL,
    source       TEXT NOT NULL,                       -- 'AUTOMACAO_PY' | 'AGENTE_IA' | 'APP'
    alert_type   TEXT NOT NULL CHECK (alert_type IN (
                   'BACKLOG_ALTO','SLA_EM_RISCO','TAXA_AVARIA','MISSORT_ALTO','EHA_ENVELHECIDO','OUTRO')),
    severity     TEXT NOT NULL CHECK (severity IN ('INFO','ATENCAO','CRITICO')),
    title        TEXT NOT NULL,
    body         TEXT NOT NULL,
    payload      TEXT,
    delivered    INTEGER NOT NULL DEFAULT 0,
    dedup_key    TEXT
);
CREATE INDEX IF NOT EXISTS ix_alerts_dedup ON alerts(dedup_key, created_at);

CREATE TABLE IF NOT EXISTS agent_runs (
    run_id        TEXT PRIMARY KEY,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    trigger       TEXT NOT NULL,                      -- 'CHAT' | 'AUTOPILOT' | 'EVAL' | 'EHA_AUTO'
    goal          TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('RODANDO','OK','FALHOU','ABORTADO','ESCALADO')),
    steps         INTEGER NOT NULL DEFAULT 0,
    tokens_in     INTEGER NOT NULL DEFAULT 0,
    tokens_out    INTEGER NOT NULL DEFAULT 0,
    final_answer  TEXT,
    error         TEXT
);

CREATE TABLE IF NOT EXISTS agent_steps (
    step_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL REFERENCES agent_runs(run_id),
    step_no       INTEGER NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('LLM','TOOL_CALL','TOOL_RESULT','GUARDRAIL','VERIFY','ERROR')),
    name          TEXT,
    input         TEXT,
    output        TEXT,
    duration_ms   INTEGER,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_steps_run ON agent_steps(run_id, step_no);
