import shutil

import numpy as np
import pytest

import netcdf_teste
import sincroniza_wrf

LISTAGEM = """\
drwxr-xr-x          4,096 2026/11/30 10:00:00 .
-rw-r--r--  2,642,957,672 2026/11/23 15:07:43 wrfd1_2026112300.nc
-rw-r--r--  3878183832 2026/11/23 15:13:43 wrfd2_2026112300.nc
-rw-r--r--        12 2026/11/23 15:13:43 LEIAME.txt
-rw-r--r--        12 2026/11/23 15:13:43 .wrfd1_2026113000.nc.Ab12Cd
"""


def test_ler_listagem_so_os_arquivos_do_wrf():
    arquivos = sincroniza_wrf.ler_listagem(LISTAGEM)
    assert arquivos == {'wrfd1_2026112300.nc': (2642957672, '2026/11/23 15:07:43'),    # com ou sem vírgulas
                        'wrfd2_2026112300.nc': (3878183832, '2026/11/23 15:13:43')}  # sem pasta, texto, temporário


def test_estaveis_e_escolher():
    antes = {'wrfd1_2026113000.nc': (10, 'a'), 'wrfd2_2026113000.nc': (5, 'a'), 'wrfd1_2026112918.nc': (10, 'b')}
    depois = {**antes, 'wrfd2_2026113000.nc': (9, 'c'), 'wrfd1_2026113006.nc': (1, 'd')}   # crescendo; novo
    prontos = sincroniza_wrf.estaveis(antes, depois)
    assert prontos == ['wrfd1_2026112918.nc', 'wrfd1_2026113000.nc']
    nomes = ['wrfd1_2026112900.nc', 'wrfd2_2026112900.nc', 'wrfd1_2026112912.nc', 'wrfd1_2026113000.nc',
             'wrfd2_2026113000.nc']
    assert sincroniza_wrf.escolher(nomes, 2) == ['wrfd1_2026112912.nc', 'wrfd1_2026113000.nc', 'wrfd2_2026113000.nc']
    assert sincroniza_wrf.escolher([], 2) == []


def _rodada(pasta, nome):
    for dominio in (1, 2):
        netcdf_teste.escrever(pasta / f'wrfd{dominio}_{nome}.nc', netcdf_teste.lats_mercator(-30, -20, 5),
                              np.arange(310, 320, 2.0))


@pytest.mark.skipif(shutil.which('rsync') is None, reason='rsync ausente')
def test_ciclo_completo_com_rsync_local(tmp_path):
    origem, destino = tmp_path / 'remoto', tmp_path / 'local'
    origem.mkdir()
    for nome in ('2026112900', '2026112906', '2026112912'):
        _rodada(origem, nome)
    destino.mkdir()
    _rodada(destino, '2026112800')                               # rodada velha: sai
    (destino / 'anotacoes.txt').write_text('não é do WRF: fica')

    copiados = sincroniza_wrf.sincronizar(str(origem), destino, manter=2, espera_s=0)
    assert copiados == ['wrfd1_2026112906.nc', 'wrfd1_2026112912.nc', 'wrfd2_2026112906.nc', 'wrfd2_2026112912.nc']
    assert sorted(caminho.name for caminho in destino.iterdir()) == ['anotacoes.txt', *copiados]
    assert (destino / copiados[0]).stat().st_mtime == (origem / copiados[0]).stat().st_mtime   # -t: data mantida

    _rodada(origem, '2026112918')                                # chega uma rodada nova
    sincroniza_wrf.sincronizar(str(origem), destino, manter=2, espera_s=0)
    assert sorted(p.name for p in destino.glob('wrf*')) == [
        'wrfd1_2026112912.nc', 'wrfd1_2026112918.nc', 'wrfd2_2026112912.nc', 'wrfd2_2026112918.nc']


@pytest.mark.skipif(shutil.which('rsync') is None, reason='rsync ausente')
def test_arquivo_que_nao_abre_e_apagado(tmp_path):
    origem, destino = tmp_path / 'remoto', tmp_path / 'local'
    origem.mkdir()
    (origem / 'wrfd1_2026113000.nc').write_bytes(b'nao e netcdf')
    with pytest.raises(sincroniza_wrf.FalhaNaCopia, match='não abre'):
        sincroniza_wrf.sincronizar(str(origem), destino, manter=2, espera_s=0)
    assert not (destino / 'wrfd1_2026113000.nc').exists()


def test_origem_inacessivel_vira_falha(tmp_path):
    with pytest.raises(sincroniza_wrf.FalhaNaCopia, match='rsync'):
        sincroniza_wrf.sincronizar(str(tmp_path / 'nao_existe'), tmp_path / 'local', manter=2, espera_s=0)
