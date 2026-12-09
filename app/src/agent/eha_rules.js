// Classificador determinístico por evidências textuais (regex) + política da EHA.
// Papel no harness: (1) baseline offline quando não há LLM, (2) segunda opinião independente
// para detectar divergência do LLM, (3) reparo de campos quando o LLM viola invariantes.

const norm = (s) => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();

const P = {
  firstMile: /(coleta|veiculo da coleta|caminhao da coleta|motorista da coleta|lona rasgada|infiltracao|chuva no bau|descarga do caminhao)/,
  sellerPack: /(reaproveitad|sem calco|sem plastico bolha|sem bercos?|fita fina|parede simples|fino demais|envelope plastico|sem preenchimento|sem caixa de transporte|acondicionamento na origem|falta de protecao|lacre do seller intact)/,
  inboundMoment: /(no (ato do )?recebimento|na descarga|doca de inbound|no inbound|recebido no inbound|pesagem de entrada|foto(grafou)? .*descarga)/,
  labelOrigin: /(etiqueta impressa|borrada desde a origem|colou a etiqueta|sobre a dobra|papel comum|tinta fraca|ilegivel desde o recebimento)/,
  labelConveyor: /(etiqueta (arrancada|descolou)|raspador|atrito com a lateral|legivel na foto de inbound|leitura ok no recebimento)/,
  conveyor: /(esteira|sorter|desviador|rampa de saida|chute|rolete|inducao da|transferencia d[ae]|arremessad)/,
  missort: /(rota errada|gaiola da rota|saca da|chute errado|erro de triagem|destino correto)/,
  dockLoading: /(carregamento|handover|garfo da empilhadeira|empilhado embaixo|bau|rampa do veiculo)/,
  outboundMove: /(gaiola da rota no staging|corredor do staging|movimentacao do staging|antes de chegar a doca|a caminho da doca)/,
  weight: /(peso declarado|balanca|divergente|kg\))/,
  lost: /(nao foi localizado|nao localizado|sem sucesso|sem leitura posterior|busca fisica)/,
  tamper: /(lacre cortado|recolocad|conteudo possivelmente faltando|violac|menor que no inbound)/,
  ambiguous: /(nao ha registro de impacto|sem marcas externas claras|foto de inbound nao foi tirada|sem rastreio de camera|nao sabe dizer onde)/,
  quebra: /(quebrad|cacos|trincad|partida|estrutura partida)/,
  vazamento: /(vazando|vazamento|frasco .* rompido|odor)/,
  molhado: /(molhad|encharcad|umidade|umido)/,
  rasgado: /(rasgad|rasgou|perfurad|produto a mostra)/,
  amassado: /(amassad|esmagad|quina)/,
  productBad: /(produto comprometido|comprometido apos inspecao)/,
  productOk: /(integro|sem dano visivel)/,
};

function damageType(t) {
  if (P.tamper.test(t)) return 'VIOLACAO';
  if (P.vazamento.test(t)) return 'VAZAMENTO';
  if (P.quebra.test(t)) return 'QUEBRA';
  if (P.molhado.test(t)) return 'MOLHADO';
  if (P.rasgado.test(t)) return 'RASGADO';
  if (P.amassado.test(t)) return 'AMASSADO';
  return 'NENHUM';
}

function severityFor(c, sizeClass) {
  if (c.damage_type === 'VIOLACAO') return 'CRITICA';
  if (c.damage_type === 'QUEBRA' && sizeClass === 'BULK' && c.responsibility === 'OPERACAO') return 'CRITICA';
  if (['QUEBRA', 'VAZAMENTO'].includes(c.damage_type) || c.resolution === 'INDENIZAR') return 'ALTA';
  if (c.damage_type === 'NENHUM' && c.resolution !== 'AGUARDANDO_ANALISE') return 'BAIXA';
  return 'MEDIA';
}

/** Resolve a tratativa pela política, dado estágio/responsável/dano. */
export function resolutionFor({ responsibility, damage_type: dmg, reason }, text = '') {
  const t = norm(text);
  if (reason === 'ETIQUETA_ILEGIVEL' || reason === 'DIVERGENCIA_PESO') return 'REETIQUETAR';
  if (reason === 'MISSORT') return 'RETRIAR';
  if (reason === 'EXTRAVIO') return 'INDENIZAR';
  if (responsibility === 'INDETERMINADO') return 'AGUARDANDO_ANALISE';
  if (responsibility === 'SELLER') return ['QUEBRA', 'VAZAMENTO'].includes(dmg) ? 'DEVOLVER_SELLER' : 'REEMBALAR_E_SEGUIR';
  if (responsibility === 'TRANSPORTADORA') return P.productBad.test(t) ? 'INDENIZAR' : 'REEMBALAR_E_SEGUIR';
  if (responsibility === 'OPERACAO') return dmg === 'QUEBRA' ? 'INDENIZAR' : 'REEMBALAR_E_SEGUIR';
  return 'AGUARDANDO_ANALISE';
}

/**
 * @returns {{classification: object, evidence: string[], confidence: number}}
 */
export function classifyByRules({ reason, description, sizeClass }) {
  const t = norm(description);
  const ev = [];
  const hit = (name) => {
    const ok = P[name].test(t);
    if (ok) ev.push(name);
    return ok;
  };
  let stage;
  let resp;
  let dmg = damageType(t);
  let confidence = 0.9;

  if (reason === 'MISSORT' || (hit('missort') && dmg === 'NENHUM')) {
    stage = 'ESTEIRA'; resp = 'OPERACAO'; dmg = 'NENHUM';
  } else if (reason === 'EXTRAVIO' || hit('lost')) {
    stage = 'INDETERMINADO'; resp = 'INDETERMINADO'; dmg = 'NENHUM';
  } else if (reason === 'DIVERGENCIA_PESO' || (hit('weight') && dmg === 'NENHUM')) {
    stage = 'INBOUND'; resp = 'SELLER'; dmg = 'NENHUM';
  } else if (reason === 'ETIQUETA_ILEGIVEL') {
    dmg = 'NENHUM';
    if (hit('labelConveyor')) { stage = 'ESTEIRA'; resp = 'OPERACAO'; }
    else if (hit('labelOrigin')) { stage = 'INDUCAO'; resp = 'SELLER'; }
    else { stage = 'INDUCAO'; resp = 'SELLER'; confidence = 0.55; }
  } else if (dmg === 'VIOLACAO' || hit('tamper')) {
    stage = 'INDETERMINADO'; resp = 'INDETERMINADO'; dmg = 'VIOLACAO';
  } else if (hit('ambiguous')) {
    stage = 'INDETERMINADO'; resp = 'INDETERMINADO';
  } else if (hit('firstMile')) {
    stage = 'FIRST_MILE'; resp = 'TRANSPORTADORA';
  } else if (hit('sellerPack') || (hit('inboundMoment') && !P.conveyor.test(t))) {
    stage = 'INBOUND'; resp = 'SELLER';
    if (!ev.includes('sellerPack')) confidence = 0.6;
  } else if (hit('outboundMove')) {
    stage = 'OUTBOUND'; resp = 'OPERACAO';
  } else if (hit('dockLoading') || /doca d\d+/.test(t)) {
    stage = 'DOCA'; resp = 'OPERACAO';
  } else if (hit('conveyor')) {
    stage = 'ESTEIRA'; resp = 'OPERACAO';
  } else {
    stage = 'INDETERMINADO'; resp = 'INDETERMINADO'; confidence = 0.4;
  }

  const c = { process_stage: stage, damage_type: dmg, responsibility: resp };
  c.resolution = resolutionFor({ ...c, reason }, description);
  c.severity = severityFor(c, sizeClass);
  return { classification: c, evidence: ev, confidence };
}
