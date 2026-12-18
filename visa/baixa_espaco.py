"""
Centro Logístico de Simulação Meteorológica
Copyright (c) 1995-2026, Instituto de Controle do Espaço Aéreo

Baixa os GeoJSONs do espaço aéreo do WFS do DECEA para config.ESPACO_DIR (data/espaco/).
Rodar a cada ciclo AIRAC (28 dias):

    ./visa.sh espaco                         (todas as camadas)
    ./visa.sh espaco tma fir                 (só algumas, pelas chaves de espaco.CAMADAS)

As camadas e os typeName vêm de espaco.CAMADAS (uma fonte só). As cartas ENRC ficam de fora:
o WFS não as conhece, são sempre imagem.

O que garante:

  - **nada estragado:** cada resposta é conferida (JSON, FeatureCollection, com feições) antes
    de entrar na pasta. Se o Cloudflare do DECEA bloquear o pedido (ele costuma barrar
    programas e devolver uma página HTML), o arquivo atual fica como está e a mensagem diz
    para baixar pelo navegador (data/espaco/LEIAME.md);

  - **nada pela metade:** grava num arquivo temporário na mesma pasta e só renomeia no fim;

  - **uma volta atrás:** o arquivo anterior vai para data/espaco/.bkp/<chave>.geojson.

Não importa o NiceGUI; é chamado como script (`python visa/baixa_espaco.py`).
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import httpx

import config
import espaco

BASE = ('https://geoaisweb.decea.mil.br/geoserver/ICA/ows?service=WFS&version=1.0.0'
        '&request=GetFeature&outputFormat=application/json&typeName=')
TEMPO_S = 120                         # as aerovias altas têm ~4 MB
AGENTE = 'cls-visa-baixa-espaco'      # identificação honesta; sem credenciais


class RespostaRuim(Exception):
    """O servidor respondeu, mas não com um GeoJSON utilizável; a mensagem já vem pronta."""


# ---------------------------------------------------------------------------
# Escolhas e conferência (funções puras, testadas)
# ---------------------------------------------------------------------------

def baixaveis() -> list[espaco.CamadaEspaco]:
    """As camadas que o WFS serve: uma camada WMS só (as cartas ENRC são várias e só imagem)."""
    return [camada for camada in espaco.CAMADAS if ',' not in camada.camadas_wms]


def url(camada: espaco.CamadaEspaco) -> str:
    """URL do WFS para baixar a camada inteira em GeoJSON."""
    return BASE + camada.camadas_wms


def escolher(chaves: list[str]) -> list[espaco.CamadaEspaco]:
    """As camadas pedidas na linha de comando; nenhuma = todas.

    Parâmetros:
        chaves: chaves de espaco.CAMADAS (ex.: ['tma', 'fir']).

    Retorna:
        As camadas, na ordem de espaco.CAMADAS.

    Erros:
        ValueError com as chaves desconhecidas e as válidas.
    """
    todas = baixaveis()
    if not chaves:
        return todas
    validas = {camada.chave for camada in todas}
    desconhecidas = sorted(set(chaves) - validas)
    if desconhecidas:
        raise ValueError(f"camada desconhecida: {', '.join(desconhecidas)} "
                         f"(válidas: {', '.join(sorted(validas))})")
    return [camada for camada in todas if camada.chave in chaves]


def conferir(conteudo: bytes, tipo: str = '') -> int:
    """Confere se a resposta é um GeoJSON com feições.

    Parâmetros:
        conteudo: o corpo da resposta.
        tipo: o Content-Type da resposta (só para a mensagem de erro).

    Retorna:
        O número de feições.

    Erros:
        RespostaRuim: página HTML (Cloudflare), erro do GeoServer (XML), JSON inválido ou vazio.
    """
    inicio = conteudo.lstrip()[:200].lower()
    if inicio.startswith((b'<!doctype html', b'<html')) or 'text/html' in tipo:
        raise RespostaRuim('veio uma página HTML (provável bloqueio do Cloudflare); '
                           'baixe pelo navegador (data/espaco/LEIAME.md)')
    if inicio.startswith(b'<'):
        raise RespostaRuim('o GeoServer respondeu com erro: ' + conteudo[:300].decode('utf-8', 'replace'))
    try:
        dados = json.loads(conteudo)
    except ValueError as erro:
        raise RespostaRuim(f'JSON inválido ({erro})') from None
    if not isinstance(dados, dict) or dados.get('type') != 'FeatureCollection':
        raise RespostaRuim('o JSON não é um FeatureCollection')
    feicoes = dados.get('features') or []
    if not feicoes:
        raise RespostaRuim('o FeatureCollection veio sem feições')
    return len(feicoes)


def gravar(conteudo: bytes, destino: Path) -> None:
    """Grava `conteudo` em `destino` sem deixar arquivo pela metade; o anterior vai para .bkp/."""
    with tempfile.NamedTemporaryFile(dir=destino.parent, prefix=f'.{destino.name}.', delete=False) as tmp:
        tmp.write(conteudo)
    if destino.exists():
        pasta_bkp = destino.parent / '.bkp'
        pasta_bkp.mkdir(exist_ok=True)
        shutil.copy2(destino, pasta_bkp / destino.name)
    os.replace(tmp.name, destino)


# ---------------------------------------------------------------------------
# Rede
# ---------------------------------------------------------------------------

def baixar(cliente: httpx.Client, camada: espaco.CamadaEspaco, pasta: Path) -> str:
    """Baixa, confere e grava uma camada.

    Retorna:
        Uma linha de resumo (feições e validade AIRAC lida do arquivo novo).

    Erros:
        RespostaRuim ou httpx.HTTPError; nesses casos o arquivo atual não é tocado.
    """
    resposta = cliente.get(url(camada))
    if resposta.status_code != 200:
        raise RespostaRuim(f'HTTP {resposta.status_code}'
                           + (' (provável bloqueio do Cloudflare)' if resposta.status_code in (403, 503) else ''))
    feicoes = conferir(resposta.content, resposta.headers.get('content-type', ''))
    destino = pasta / f'{camada.chave}.geojson'
    gravar(resposta.content, destino)
    emenda, proxima = espaco.validade(destino)
    if not proxima:   # as áreas P/R/D não trazem emenda: o painel usa a idade do arquivo
        return f'{feicoes} feições (o arquivo não traz a data AIRAC)'
    return f'{feicoes} feições, AIRAC {emenda or "?"}, válido até {proxima}'


def main(argumentos: list[str]) -> int:
    """Baixa as camadas pedidas (ou todas). Retorna 0 se todas deram certo, 1 se alguma falhou."""
    try:
        camadas = escolher(argumentos)
    except ValueError as erro:
        print(f'erro: {erro}', file=sys.stderr)
        return 2
    pasta = config.ESPACO_DIR
    pasta.mkdir(parents=True, exist_ok=True)
    falhas = 0
    with httpx.Client(timeout=TEMPO_S, follow_redirects=True, headers={'User-Agent': AGENTE}) as cliente:
        for camada in camadas:
            print(f'{camada.chave + ".geojson":26} ', end='', flush=True)
            try:
                print('ok: ' + baixar(cliente, camada, pasta))
            except (RespostaRuim, httpx.HTTPError) as erro:
                falhas += 1
                print(f'FALHOU: {erro}')
    if falhas:
        print(f'\n{falhas} de {len(camadas)} camada(s) falharam; os arquivos delas ficaram como estavam.',
              file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
