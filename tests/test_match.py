"""Casamento por título: tem que casar o mesmo produto e NUNCA casar parecido-mas-diferente."""
import pytest

from cacador.match import same_product, signature

ZOOM_IP = "iPhone 17 256GB"


@pytest.mark.parametrize("a,b,expected", [
    ("Apple iPhone 17 256GB Preto", ZOOM_IP, True),
    ("iPhone 17 256 GB - Branco", ZOOM_IP, True),                        # "256 GB" separado
    ("Apple iPhone 17 128GB Preto", ZOOM_IP, False),                     # capacidade diferente
    ("Apple iPhone 17 Pro 256GB", ZOOM_IP, False),                       # Pro x normal
    ("Apple iPhone 17 Pro Max 256GB", "iPhone 17 Pro 256GB", False),     # Pro Max x Pro
    ("Placa de Vídeo RTX 4060 Ti 8GB", "Placa de Vídeo RTX 4060 8GB", False),
    ("Placa de Video MSI RTX 5060 Shadow 2X OC 8GB", "Placa de Vídeo MSI GeForce RTX 5060 Shadow 2X OC, 8GB GDDR7", False),  # GDDR7 vira token extra: na dúvida, não casa
    ("Console PlayStation 5 Slim Digital 1TB", "Console PlayStation 5 Slim 1TB", False),  # Digital x com leitor
    ("Smartphone Samsung Galaxy A17 128GB 4GB RAM Preto", "Samsung Galaxy A17 128GB 4GB", True),
    ("Capa iPhone 17 256GB", ZOOM_IP, True),   # assinatura igual... por isso o filtro de acessórios roda ANTES
])
def test_same_product(a, b, expected):
    assert same_product(a, b) is expected


def test_vague_titles_never_match():
    assert not same_product("Fone Bluetooth", "Fone Bluetooth")      # sem números: vago demais
    assert signature("Apple iPhone 17 256GB Preto") == signature("iPhone 17 256 GB")
