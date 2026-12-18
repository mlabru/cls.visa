import json

import pytest

import baixa_espaco


def test_baixaveis_sem_as_cartas_enrc():
    chaves = [camada.chave for camada in baixa_espaco.baixaveis()]
    assert len(chaves) == 9 and 'cartas_altas' not in chaves and 'cartas_baixas' not in chaves
    tma = next(c for c in baixa_espaco.baixaveis() if c.chave == 'tma')
    assert baixa_espaco.url(tma).endswith('&outputFormat=application/json&typeName=ICA:TMA')


def test_escolher():
    assert len(baixa_espaco.escolher([])) == 9
    assert [c.chave for c in baixa_espaco.escolher(['tma', 'fir'])] == ['fir', 'tma']   # ordem de CAMADAS
    with pytest.raises(ValueError, match='cartas_altas'):
        baixa_espaco.escolher(['cartas_altas'])


def test_conferir():
    bom = json.dumps({'type': 'FeatureCollection', 'features': [{'type': 'Feature'}] * 3}).encode()
    assert baixa_espaco.conferir(bom) == 3
    ruins = [b'<!DOCTYPE html><html>Just a moment...</html>',            # Cloudflare
             b'<?xml version="1.0"?><ServiceExceptionReport/>',           # erro do GeoServer
             b'{"type": "FeatureCollection"',                             # cortado
             b'{"type": "FeatureCollection", "features": []}']            # vazio
    for conteudo in ruins:
        with pytest.raises(baixa_espaco.RespostaRuim):
            baixa_espaco.conferir(conteudo)
    with pytest.raises(baixa_espaco.RespostaRuim, match='Cloudflare'):
        baixa_espaco.conferir(b'qualquer', 'text/html; charset=utf-8')


def test_gravar_guarda_o_anterior(tmp_path):
    destino = tmp_path / 'tma.geojson'
    baixa_espaco.gravar(b'velho', destino)
    assert not (tmp_path / '.bkp').exists()
    baixa_espaco.gravar(b'novo', destino)
    assert destino.read_bytes() == b'novo'
    assert (tmp_path / '.bkp' / 'tma.geojson').read_bytes() == b'velho'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['.bkp', 'tma.geojson']   # sem temporários
