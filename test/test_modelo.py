import dataclasses
import io
import math
from datetime import UTC, datetime

import numpy as np
import pytest
from PIL import Image

import config
import geo
import modelo
from netcdf_teste import INICIO, NIVEIS, lats_mercator


def test_lista_rodadas_agrupa_dominios(rodada):
    rodadas = modelo.listar_rodadas(rodada)
    assert [r.nome for r in rodadas] == ['2026112300', '2026112212']
    assert [c.name for c in rodadas[0].arquivos] == ['wrfd1_2026112300.nc', 'wrfd2_2026112300.nc']
    assert rodadas[0].inicio == INICIO
    assert modelo.rodada_por_nome('2026112300', rodada) == rodadas[0]
    assert modelo.rodada_por_nome('2026010100', rodada) is None


def test_cabecalho_datas_no_calendario_do_arquivo(rodada):
    # Com o datetime do Python (gregoriano proléptico) sairia 25/11: dois dias errado.
    info = modelo.cabecalho(rodada / 'wrfd1_2026112300.nc')
    assert info.horarios[0] == INICIO and info.horarios[2] == datetime(2026, 11, 23, 2, tzinfo=UTC)
    assert info.niveis_hpa == tuple(NIVEIS)
    sul_oeste, norte_leste = info.grade.limites()
    assert sul_oeste[1] == pytest.approx(-50) and norte_leste[1] == pytest.approx(-40)   # 0..360 → -180..180
    assert sul_oeste[0] < -30 < -20 < norte_leste[0]                                    # meia célula além


def test_recusa_grade_fora_de_mercator():
    lats = np.arange(-35, -13, 0.13)          # igualmente espaçadas em graus: não é Mercator
    with pytest.raises(modelo.Indisponivel, match='Mercator'):
        modelo.grade_das_coordenadas(lats, np.arange(300, 320, 0.16))


def test_grade_indice():
    grade = modelo.grade_das_coordenadas(lats_mercator(-30, -20, 11), np.arange(-50, -39.5, 1.0))
    assert grade.indice(-20, -50) == (0, 0)          # canto noroeste: linha 0 é o norte
    assert grade.indice(-30, -40) == (10, 10)
    assert grade.indice(-10, -45) is None


def test_dominios_sao_camadas_separadas(rodada):
    rodada_ = modelo.listar_rodadas(rodada)[0]
    assert rodada_.dominios() == (1, 2)
    refletividade = modelo.POR_CHAVE['refletividade']
    d1, grade_d1 = modelo.campo_do_dominio(rodada_, refletividade, INICIO, dominio=1)
    d2, grade_d2 = modelo.campo_do_dominio(rodada_, refletividade, INICIO, dominio=2)
    assert (grade_d1.passo_lon, grade_d2.passo_lon) == (pytest.approx(0.5), pytest.approx(0.1))
    assert np.allclose(grade_d2.limites(), modelo.limites_da_rodada(rodada_, 2))
    assert modelo.valor_no_ponto(d1, grade_d1, -25, -45) == 10            # o d1 não recebe o d2 por cima
    assert modelo.valor_no_ponto(d2, grade_d2, -25, -45) == 50
    assert modelo.valor_no_ponto(d2, grade_d2, -28, -48) is None          # fora do d2
    with pytest.raises(modelo.Indisponivel, match='domínio d3'):
        rodada_.arquivo(3)


def test_chuva_da_ultima_hora(rodada):
    caminho = rodada / 'wrfd1_2026112300.nc'
    chuva = modelo.POR_CHAVE['chuva_1h']
    assert np.isnan(modelo.ler_campo(caminho, chuva, INICIO)).all()       # sem horário anterior
    uma_hora = modelo.ler_campo(caminho, chuva, datetime(2026, 11, 23, 1, tzinfo=UTC))
    assert np.allclose(uma_hora, 4.0)                                     # (2 + 2) − (0 + 0)


def test_campo_por_nivel_unidade_e_sem_valor(rodada):
    caminho = rodada / 'wrfd1_2026112300.nc'
    vento = modelo.ler_campo(caminho, modelo.POR_CHAVE['vento'], INICIO, 500)
    assert np.allclose(vento, 10 * modelo.KT_POR_MS)
    temperatura = modelo.ler_campo(caminho, modelo.POR_CHAVE['temperatura'], INICIO, 1000)
    assert np.isnan(temperatura[-1]).all() and not np.isnan(temperatura[0]).any()   # 1ª linha do arquivo = sul
    with pytest.raises(modelo.Indisponivel, match='nível'):
        modelo.ler_campo(caminho, modelo.POR_CHAVE['vento'], INICIO, 700)
    with pytest.raises(modelo.Indisponivel, match='horário'):
        modelo.ler_campo(caminho, modelo.POR_CHAVE['vento'], datetime(2026, 11, 24, tzinfo=UTC), 500)
    with pytest.raises(modelo.Indisponivel, match='variável'):
        modelo.ler_campo(caminho, dataclasses.replace(modelo.POR_CHAVE['cape'], variavel='nada'), INICIO)


def test_indices_de_cor():
    paleta = ((20, '#000001'), (40, '#000002'))
    valores = np.array([[np.nan, 5, 20, 39.9, 40, 99]])
    assert modelo.indices_de_cor(valores, paleta).tolist() == [[0, 0, 1, 1, 2, 2]]


def test_rota_devolve_png(rodada):
    status, conteudo, tipo = modelo.buscar_imagem('2026112300', 'refletividade', '2026112301', pasta=rodada)
    assert (status, tipo) == (200, 'image/png')
    imagem = Image.open(io.BytesIO(conteudo))
    assert imagem.mode == 'P' and imagem.info['transparency'] == 0
    assert imagem.width == 20 and set(np.unique(np.asarray(imagem))) == {0}   # d1: 10° em 0,5°; 11 dBZ transparente
    imagem = Image.open(io.BytesIO(modelo.buscar_imagem('2026112300', 'refletividade', '2026112301',
                                                        pasta=rodada, dominio=2)[1]))
    assert imagem.width == 20 and set(np.unique(np.asarray(imagem))) == {7}   # d2: 2° em 0,1°; 51 dBZ
    assert modelo.buscar_imagem('2026112300', 'refletividade', '2026112301', pasta=rodada, dominio=3)[0] == 404

    assert modelo.buscar_imagem('2026112300', 'nada', '2026112301', pasta=rodada)[0] == 404
    assert modelo.buscar_imagem('2026112300', 'refletividade', '23/11', pasta=rodada)[0] == 400
    assert modelo.buscar_imagem('2020010100', 'refletividade', '2026112301', pasta=rodada)[0] == 404
    assert modelo.buscar_imagem('2026112300', 'refletividade', '2026113000', pasta=rodada)[0] == 404


def test_arquivos_reais_estao_em_mercator():
    rodadas = modelo.listar_rodadas(config.MODELO_DIR)
    if not rodadas:
        pytest.skip('pasta do modelo ausente nesta máquina')
    for caminho in rodadas[0].arquivos:
        info = modelo.cabecalho(caminho)
        assert info.horarios[0] == rodadas[0].inicio, caminho.name


def test_textos_e_escolhas_para_a_tela(rodada):
    rodada_ = modelo.listar_rodadas(rodada)[0]
    horarios = modelo.horarios_da_rodada(rodada_)
    assert modelo.horario_mais_proximo(horarios, datetime(2026, 11, 23, 1, 20, tzinfo=UTC)) == horarios[1]
    assert modelo.horario_mais_proximo(horarios, datetime(2027, 1, 1, tzinfo=UTC)) == horarios[-1]
    assert modelo.horario_mais_proximo((), INICIO) is None
    assert modelo.rotulo_horario(datetime(2026, 11, 24, 18, tzinfo=UTC), INICIO) == '24/11 18Z (+42 h)'
    assert modelo.nivel_do_fl(340) == 250
    assert modelo.url_imagem(rodada_, modelo.POR_CHAVE['vento'], horarios[1], 340, 2) == \
        '/modelo/imagem?r=2026112300&d=2&c=vento&h=2026112301&n=250'
    assert modelo.url_imagem(rodada_, modelo.POR_CHAVE['cape'], horarios[1], 340).endswith('h=2026112301')


def test_paletas_crescentes_e_cores_validas():
    for campo in modelo.CAMPOS:
        limites = [limite for limite, _ in campo.paleta]
        assert limites == sorted(set(limites)), campo.chave
        assert all(len(cor) == 7 and cor[0] == '#' for _, cor in campo.paleta), campo.chave
        assert len(campo.paleta) < 255, campo.chave          # índice 0 é o transparente, um byte por pixel


def _nivel(hpa, temperatura):
    return modelo.NivelPerfil(hpa, 0, temperatura, None, None, None, None)


def test_perfil_pelo_dominio_mais_fino(rodada):
    rodada_ = modelo.listar_rodadas(rodada)[0]
    uma_hora = datetime(2026, 11, 23, 1, tzinfo=UTC)
    no_d2 = modelo.perfil(rodada_, uma_hora, -25, -45)
    assert no_d2.arquivo.name == 'wrfd2_2026112300.nc' and no_d2.resolucao_km == pytest.approx(10, rel=0.1)
    assert [nivel.hpa for nivel in no_d2.niveis] == NIVEIS                    # de baixo para cima
    topo = no_d2.niveis[-1]
    assert (topo.fl, topo.temperatura, topo.orvalho, topo.umidade) == (340, -20, -25, 50)
    assert (topo.direcao, topo.velocidade_kt) == (270, 19)                    # 10 m/s de oeste
    assert (no_d2.cape, no_d2.refletividade, no_d2.chuva_1h) == (1000, 51, pytest.approx(4.0))

    no_d1 = modelo.perfil(rodada_, INICIO, -29.95, -48)                      # linha mais ao sul do d1
    assert no_d1.arquivo.name == 'wrfd1_2026112300.nc'
    assert [nivel.hpa for nivel in no_d1.niveis] == NIVEIS[1:]                # 1000 hPa abaixo do terreno
    assert no_d1.chuva_1h is None                                             # primeiro horário: sem anterior

    assert modelo.perfil(rodada_, INICIO, 0, 0) is None                        # fora da área
    with pytest.raises(modelo.Indisponivel, match='horário'):
        modelo.perfil(rodada_, datetime(2026, 12, 1, tzinfo=UTC), -25, -45)


def test_isotermas():
    niveis = (_nivel(1000, 10), _nivel(850, 2), _nivel(700, -6), _nivel(500, -20))
    hpa, altitude = modelo.isoterma(niveis)
    assert hpa == pytest.approx(850 * (700 / 850) ** 0.25) and altitude is None   # 2 °C de 8: 1/4 do caminho em ln(p)
    assert modelo.texto_isoterma(niveis).startswith('FL0')
    assert modelo.isoterma(niveis, -10)[0] == pytest.approx(700 * (500 / 700) ** (4 / 14))   # −10: 4 °C de 14
    com_altitude = tuple(dataclasses.replace(nivel, altitude_m=1000.0 * indice) for indice, nivel in enumerate(niveis))
    assert modelo.isoterma(com_altitude)[1] == pytest.approx(1250)                 # 1/4 entre 1000 e 2000 m
    assert modelo.texto_isoterma(com_altitude).endswith('altitude 1\u202f250 m')
    assert modelo.texto_isoterma((_nivel(850, -2), _nivel(700, -8))).startswith('abaixo do primeiro nível')
    assert modelo.texto_isoterma((_nivel(850, 5), _nivel(700, 1))) == 'acima de todos os níveis'
    assert modelo.texto_isoterma(()) == 'sem níveis'


def test_grade_regular_preserva_os_valores():
    grade = modelo.grade_das_coordenadas(lats_mercator(-30, -20, 50), np.arange(-50, -40, 0.2) + 0.1)
    linhas = np.repeat(np.arange(grade.ny, dtype=float)[:, None], grade.nx, axis=1)   # valor = linha de origem
    regular, lat_inicial, lon_inicial = modelo.para_grade_regular(linhas, grade, 0.5)
    assert regular.shape == (20, 20) and lon_inicial == pytest.approx(-49.75)
    for linha, lat in enumerate(lat_inicial - np.arange(regular.shape[0]) * 0.5):
        assert regular[linha, 0] == grade.indice(lat, -49.75)[0]                    # o vizinho certo


def test_vento_velocity(rodada):
    rodada_ = modelo.listar_rodadas(rodada)[0]
    u, v = modelo.vento_velocity(rodada_, INICIO, 250)
    cabecalho = u['header']
    assert (cabecalho['parameterNumber'], v['header']['parameterNumber']) == (2, 3)
    assert cabecalho['dx'] == cabecalho['dy'] == 0.5                                # o passo do d1 (> 0,25°)
    assert len(u['data']) == cabecalho['nx'] * cabecalho['ny']
    assert set(u['data']) == {10.0} and set(v['data']) == {0.0}                   # vento de oeste, m/s
    assert cabecalho['refTime'] == '2026-11-23T00:00:00Z' and cabecalho['forecastTime'] == 0
    assert modelo.vento_velocity(rodada_, INICIO, 250)[0] is u                    # do cache
    with pytest.raises(modelo.Indisponivel, match='nível'):
        modelo.vento_velocity(rodada_, INICIO, 700)


def test_registro_velocity_sem_valor_vira_null():
    registro = modelo._registro_velocity(np.array([[1.234, np.nan]]), 2, -20, -50, 0.25, INICIO, 3)
    assert registro['data'] == [1.23, None] and registro['header']['forecastTime'] == 3


def test_ellrod_ti1_analitico():
    # u = α·x + β·z, v = 0: deformação α (estiramento), cisalhamento vertical β; TI1 = α·β
    alfa, beta, passo_lon, passo_y = 1e-4, 0.01, 0.1, 0.002
    largura_m = math.radians(passo_lon) * geo.RAIO_TERRA_KM * 1000        # no equador, cos = 1
    x = np.arange(5) * largura_m
    z = np.arange(3) * 1000.0
    u = alfa * x[None, None, :] + beta * z[:, None, None] + np.zeros((3, 4, 5))
    v = np.zeros_like(u)
    altura = z[:, None, None] + np.zeros_like(u)
    ti1 = modelo.ellrod_ti1(u, v, altura, passo_lon, passo_y, np.zeros(4))
    assert np.allclose(ti1, alfa * beta * 1e7)                               # = 10


def test_agua_super_resfriada_e_categoria():
    temperatura = np.array([5.0, 0.0, -10.0, -25.0, np.nan])
    assert np.allclose(modelo.agua_super_resfriada(temperatura, np.full(5, 1e-3)),
                       [np.nan, 1, 1, np.nan, np.nan], equal_nan=True)
    gelo = modelo.POR_CHAVE['gelo']
    assert [modelo.categoria(gelo, valor) for valor in (None, 0.01, 0.05, 0.3, 0.9, float('nan'))] == \
        [None, None, 'leve', 'moderado', 'forte', None]
    assert modelo.categoria(modelo.POR_CHAVE['vento'], 50) is None            # campo sem rótulos


def test_indices_no_mapa(rodada):
    rodada_ = modelo.listar_rodadas(rodada)[0]
    ceu_claro, convectiva = modelo.POR_CHAVE['turbulencia'], modelo.POR_CHAVE['turbulencia_conv']
    # d1: 10 dBZ simulados, sem convecção; d2: 50 dBZ, tudo convectivo
    assert np.allclose(modelo.campo_do_dominio(rodada_, ceu_claro, INICIO, 250, 1)[0], 0)   # vento uniforme
    assert np.isnan(modelo.campo_do_dominio(rodada_, convectiva, INICIO, 250, 1)[0]).all()
    assert np.isnan(modelo.campo_do_dominio(rodada_, ceu_claro, INICIO, 250, 2)[0]).all()
    assert np.allclose(modelo.campo_do_dominio(rodada_, convectiva, INICIO, 250, 2)[0], 0)
    with pytest.raises(modelo.Indisponivel, match='FL240, FL340, FL390 e FL450'):
        modelo.campo_do_dominio(rodada_, ceu_claro, INICIO, 500)
    gelo, _ = modelo.campo_do_dominio(rodada_, modelo.POR_CHAVE['gelo'], INICIO, 500)
    assert np.allclose(gelo, 0.3)                                            # −20 °C com 0,3 g/kg
    chuva, _ = modelo.campo_do_dominio(rodada_, modelo.POR_CHAVE['chuva_congelante'], INICIO, 500)
    assert np.allclose(chuva, 0.2)


def test_separar_conveccao_e_chuva_congelante():
    ti1 = np.array([5.0, 9.0, 13.0])
    refletividade = np.array([10.0, 30.0, np.nan])
    assert np.allclose(modelo.separar_conveccao(ti1, refletividade, False), [5, np.nan, 13], equal_nan=True)
    assert np.allclose(modelo.separar_conveccao(ti1, refletividade, True), [np.nan, 9, np.nan], equal_nan=True)
    assert np.allclose(modelo.chuva_super_resfriada(np.array([2.0, 0.0, -30.0]), np.full(3, 1e-4)),
                       [np.nan, 0.1, 0.1], equal_nan=True)


def test_campos_de_superficie(rodada):
    rodada_ = modelo.listar_rodadas(rodada)[0]
    caminho = rodada_.arquivo(1)
    assert np.allclose(modelo.ler_campo(caminho, modelo.POR_CHAVE['temperatura_2m'], INICIO), 27)   # 300,15 K
    assert np.allclose(modelo.ler_campo(caminho, modelo.POR_CHAVE['nuvens_baixas'], INICIO), 50)    # 0,5 → %
    assert np.allclose(modelo.ler_campo(caminho, modelo.POR_CHAVE['onda_longa'], INICIO), 150)
    sem_teto = dataclasses.replace(modelo.POR_CHAVE['onda_longa'], teto=100)
    assert np.isnan(modelo.ler_campo(caminho, sem_teto, INICIO)).all()     # acima do teto: transparente


def test_perfil_com_turbulencia_e_gelo(rodada):
    rodada_ = modelo.listar_rodadas(rodada)[0]
    perfil = modelo.perfil(rodada_, INICIO, -25, -45)
    assert perfil.dominio == 2 and perfil.em_conveccao                            # 50 dBZ simulados no d2
    niveis = {nivel.hpa: nivel for nivel in perfil.niveis}
    assert [hpa for hpa, nivel in niveis.items() if nivel.turbulencia is not None] == [250]   # só os níveis da equipe
    assert niveis[250].turbulencia == pytest.approx(0)
    assert niveis[500].gelo == pytest.approx(0.3) and niveis[500].chuva_congelante == pytest.approx(0.2)
    assert niveis[500].altitude_m == pytest.approx(3000)                         # geopotencial: 1 km por nível
