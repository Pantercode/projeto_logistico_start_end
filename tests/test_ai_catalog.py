"""O catálogo criado por IA não pode ter nomes repetidos, placeholders (AAA/BBB/Teste) nem marcas reais."""

import json

import pytest

from conftest import ROOT
from soc_generator.ai_catalog import audit_catalog, validate_operator, validate_product, validate_seller

CATALOG = ROOT / "data" / "ai_catalog.json"


@pytest.mark.skipif(not CATALOG.exists(), reason="catálogo de IA ainda não gerado")
def test_committed_catalog_passes_audit():
    cat = json.loads(CATALOG.read_text(encoding="utf-8"))
    assert audit_catalog(cat) == []


@pytest.mark.parametrize("bad", ["Loja AAA", "Seller BBB", "Produto Teste", "Loja 1", "Seller A", "n/a", "xxxx", "Exemplo Ltda", "12345"])
def test_placeholders_are_rejected(bad):
    assert validate_seller(bad) or validate_product(bad)


@pytest.mark.parametrize("bad", ["Mercado Livre Ofertas", "Casa Shopee", "Capinha para iPhone 15"])
def test_real_brands_are_rejected(bad):
    assert validate_seller(bad) or validate_product(bad)


@pytest.mark.parametrize("good", ["Ateliê Ipê Amarelo", "Ferragens Vale do Ribeira", "Na Medida Calçados"])
def test_plausible_sellers_pass(good):
    assert validate_seller(good) == []


def test_operator_names_need_first_and_last_name():
    assert validate_operator("Joana") != []
    assert validate_operator("joana silva") != []
    assert validate_operator("Joana Ribeiro da Costa") == []
