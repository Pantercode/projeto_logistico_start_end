// Política de tratativa da EHA: enums, tabela de decisão e invariantes.
// É compartilhada pelo classificador por regras, pelo prompt do LLM e pelo validador da saída.

// Valores aceitos em cada campo da classificação; o mesmo conjunto vale para o schema do Gemini e para o banco.
export const ENUMS = {
  process_stage: ['FIRST_MILE', 'INBOUND', 'INDUCAO', 'ESTEIRA', 'OUTBOUND', 'DOCA', 'INDETERMINADO'],
  damage_type: ['QUEBRA', 'AMASSADO', 'RASGADO', 'MOLHADO', 'VAZAMENTO', 'VIOLACAO', 'NENHUM'],
  responsibility: ['OPERACAO', 'SELLER', 'TRANSPORTADORA', 'INDETERMINADO'],
  resolution: ['REEMBALAR_E_SEGUIR', 'REETIQUETAR', 'RETRIAR', 'DEVOLVER_SELLER', 'DESCARTE', 'INDENIZAR', 'AGUARDANDO_ANALISE'],
  severity: ['BAIXA', 'MEDIA', 'ALTA', 'CRITICA'],
};

// Campos que a classificação precisa preencher, na ordem em que entram no voto por maioria.
export const FIELDS = ['process_stage', 'damage_type', 'responsibility', 'resolution'];

/** Texto da política usado no prompt do LLM (mesma lógica dos invariantes abaixo). */
export const POLICY_TEXT = `
POLÍTICA DE TRATATIVA DA EHA (Exception Handling Area) — siga à risca.

1) ONDE ocorreu (process_stage) e QUEM responde (responsibility):
- FIRST_MILE / TRANSPORTADORA: volume JÁ CHEGOU danificado por causa do veículo da coleta (chuva no baú, lona rasgada,
  empilhamento excessivo no caminhão da coleta), registrado na descarga.
- INBOUND / SELLER: dano ou problema causado pelo acondicionamento/cadastro do seller, constatado no recebimento:
  caixa reaproveitada, sem calço/plástico bolha, fita fraca, papelão fino, envelope para item de vidro, caixa grande sem
  preenchimento; ou divergência entre peso declarado e peso medido na balança do inbound.
- INDUCAO / SELLER: etiqueta com problema DE ORIGEM (impressa borrada, tinta fraca, colada na dobra) — falha já na leitura da indução.
- ESTEIRA / OPERACAO: dano ou erro durante a triagem: queda da esteira, prensado pelo desviador do sorter, esmagado na
  rampa/chute, arremessado na indução, rasgado por rolete, etiqueta arrancada/descolada pela esteira (que estava legível
  no inbound), missort (volume na gaiola/saca da rota errada).
- OUTBOUND / OPERACAO: dano na movimentação do staging/gaiola ATÉ a doca (antes do carregamento).
- DOCA / OPERACAO: dano DURANTE o carregamento/handover na doca (paleteira, garfo da empilhadeira, empilhamento no baú, rampa do veículo).
- INDETERMINADO / INDETERMINADO: não há evidência de onde ocorreu (sem foto de inbound, sem câmera, sem registro), extravio
  (volume não localizado) ou violação/suspeita de furto.

2) TIPO de dano (damage_type): QUEBRA (peças quebradas, vidro/tela trincada, estrutura partida), AMASSADO, RASGADO,
   MOLHADO (umidade/chuva), VAZAMENTO (líquido vazando), VIOLACAO (lacre cortado/recolocado, conteúdo faltando),
   NENHUM (etiqueta, missort, divergência de peso, extravio).

3) TRATATIVA (resolution):
- SELLER + QUEBRA ou VAZAMENTO -> DEVOLVER_SELLER.  SELLER + RASGADO com produto íntegro -> REEMBALAR_E_SEGUIR.
- TRANSPORTADORA: produto íntegro -> REEMBALAR_E_SEGUIR; produto comprometido -> INDENIZAR.
- OPERACAO + QUEBRA -> INDENIZAR.  OPERACAO + AMASSADO/RASGADO com produto íntegro -> REEMBALAR_E_SEGUIR.
- Etiqueta ilegível (qualquer responsável) -> REETIQUETAR.  Divergência de peso -> REETIQUETAR.
- Missort -> RETRIAR.  Extravio -> INDENIZAR.
- Avaria ou violação sem evidência de origem (INDETERMINADO) -> AGUARDANDO_ANALISE (precisa de humano).

4) SEVERIDADE: BAIXA (etiqueta, missort, peso), MEDIA (amassado/rasgado/molhado com produto íntegro),
   ALTA (quebra, vazamento, extravio, produto comprometido), CRITICA (quebra de BULK ou violação).

Nunca invente fatos que não estão na descrição. Se a evidência for insuficiente, use INDETERMINADO e AGUARDANDO_ANALISE.
`.trim();

/**
 * Invariantes de consistência entre os campos. Retorna lista de violações (vazia = ok).
 * Pega erros "lógicos" do LLM — ex.: SELLER responsável por queda na esteira.
 */
export function checkInvariants(c) {
  const v = [];
  for (const f of [...FIELDS, 'severity']) {
    if (!ENUMS[f].includes(c[f])) v.push(`${f} fora do domínio: ${c[f]}`);
  }
  const stageResp = {
    FIRST_MILE: ['TRANSPORTADORA'],
    INBOUND: ['SELLER', 'TRANSPORTADORA'],
    INDUCAO: ['SELLER', 'OPERACAO'],
    ESTEIRA: ['OPERACAO'],
    OUTBOUND: ['OPERACAO'],
    DOCA: ['OPERACAO'],
    INDETERMINADO: ['INDETERMINADO'],
  };
  if (stageResp[c.process_stage] && !stageResp[c.process_stage].includes(c.responsibility)) {
    v.push(`responsável ${c.responsibility} incompatível com estágio ${c.process_stage}`);
  }
  if (c.responsibility === 'SELLER' && ['QUEBRA', 'VAZAMENTO'].includes(c.damage_type) && c.resolution !== 'DEVOLVER_SELLER') {
    v.push('dano do seller com quebra/vazamento deve ser DEVOLVER_SELLER');
  }
  if (c.responsibility === 'OPERACAO' && c.damage_type === 'QUEBRA' && c.resolution !== 'INDENIZAR') {
    v.push('quebra causada pela operação deve ser INDENIZAR');
  }
  if (c.resolution === 'DEVOLVER_SELLER' && c.responsibility !== 'SELLER') v.push('só devolve ao seller se o seller é o responsável');
  if (c.resolution === 'RETRIAR' && c.damage_type !== 'NENHUM') v.push('RETRIAR só para missort sem dano');
  if (c.damage_type === 'VIOLACAO' && c.resolution !== 'AGUARDANDO_ANALISE') v.push('violação exige análise humana');
  if (c.responsibility === 'INDETERMINADO' && c.damage_type !== 'NENHUM' && c.resolution !== 'AGUARDANDO_ANALISE') {
    v.push('avaria de origem indeterminada exige AGUARDANDO_ANALISE');
  }
  return v;
}

/** JSON Schema (formato OpenAPI do Gemini) da saída do classificador. */
export const CLASSIFICATION_SCHEMA = {
  type: 'OBJECT',
  properties: {
    evidencias: {
      type: 'ARRAY',
      description: 'Trechos LITERAIS da descrição que sustentam a decisão (no máximo 4).',
      items: { type: 'STRING' },
    },
    process_stage: { type: 'STRING', enum: ENUMS.process_stage },
    damage_type: { type: 'STRING', enum: ENUMS.damage_type },
    responsibility: { type: 'STRING', enum: ENUMS.responsibility },
    resolution: { type: 'STRING', enum: ENUMS.resolution },
    severity: { type: 'STRING', enum: ENUMS.severity },
    confianca: { type: 'NUMBER', description: 'Confiança de 0 a 1 na classificação completa.' },
    justificativa: { type: 'STRING', description: 'Uma frase objetiva em português.' },
  },
  required: ['evidencias', 'process_stage', 'damage_type', 'responsibility', 'resolution', 'severity', 'confianca', 'justificativa'],
  propertyOrdering: ['evidencias', 'process_stage', 'damage_type', 'responsibility', 'resolution', 'severity', 'confianca', 'justificativa'],
};
