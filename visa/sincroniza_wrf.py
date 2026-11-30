"""
Centro Logístico de Simulação Meteorológica
Copyright (c) 1995-2026, Instituto de Controle do Espaço Aéreo

Cópia automática das rodadas do WRF: do diretório remoto do ICEA (por SSH) para a pasta do
modelo (config.MODELO_DIR), de onde o CLS Visa lê.

    ./visa.sh wrf                (uma vez, à mão)

Com o serviço instalado (./visa.sh servico instalar) e VISA_WRF_ORIGEM no .env, um timer do
systemd roda isto a cada 15 min (log em logs/wrf.log).

O que garante:

  - **só as rodadas mais novas:** as config.WRF_MANTER mais recentes do diretório remoto
    (cada rodada tem ~6,5 GB e são 4 por dia); as mais antigas da pasta local são apagadas;

  - **nada pela metade:** o diretório remoto é listado duas vezes, com config.WRF_ESPERA_S
    entre elas, e só é copiado o arquivo que não mudou de tamanho nem de data (o WRF pode
    ainda estar gravando). O rsync grava num arquivo oculto e só renomeia no fim, então o
    CLS Visa nunca vê uma cópia incompleta;

  - **arquivo conferido:** depois de copiado, o cabeçalho é lido (`modelo.cabecalho`: grade
    Mercator, datas, níveis); se não der, o arquivo é apagado e o erro vai para o log;

  - **uma cópia por vez:** uma trava (logs/wrf.lock) impede duas cópias juntas (o timer e
    uma chamada à mão).

O SSH precisa entrar sem senha (chave), porque roda sem ninguém olhando: veja o GUIA.
Não importa o NiceGUI; é chamado como script (`python visa/sincroniza_wrf.py`).
"""
import fcntl
import logging
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import config
import modelo

log = logging.getLogger('wrf')

# Uma linha de `rsync --list-only --no-h`: permissões, tamanho, data, hora, nome
_LINHA = re.compile(r'^-\S*\s+([\d,.]+)\s+(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d)\s+(wrfd\d+_\d{10}\.nc)$')
_SSH = 'ssh -o BatchMode=yes -o ConnectTimeout=20'   # BatchMode: sem chave, falha em vez de pedir senha


class FalhaNaCopia(Exception):
    """O rsync ou o SSH falhou; a mensagem já vem pronta para o log."""


# ---------------------------------------------------------------------------
# Escolhas (funções puras, testadas)
# ---------------------------------------------------------------------------

def ler_listagem(texto: str) -> dict[str, tuple[int, str]]:
    """Os arquivos do WRF numa listagem do rsync.

    Parâmetros:
        texto: a saída de `rsync --list-only --no-h <origem>/`.

    Retorna:
        nome -> (tamanho em bytes, data e hora como o rsync escreveu). Outros arquivos e
        pastas ficam de fora.
    """
    arquivos = {}
    for linha in texto.splitlines():
        partes = _LINHA.match(linha.strip())
        if partes:
            arquivos[partes.group(3)] = (int(re.sub(r'[,.]', '', partes.group(1))), partes.group(2))
    return arquivos


def estaveis(antes: dict[str, tuple[int, str]], depois: dict[str, tuple[int, str]]) -> list[str]:
    """Os arquivos que não mudaram entre as duas listagens (o WRF terminou de gravá-los)."""
    return sorted(nome for nome, info in depois.items() if antes.get(nome) == info)


def _rodada(nome: str) -> str:
    """'wrfd2_2026112300.nc' -> '2026112300'."""
    return nome.split('_')[1].removesuffix('.nc')


def escolher(nomes: list[str], manter: int) -> list[str]:
    """Os arquivos das `manter` rodadas mais recentes (todos os domínios de cada uma).

    Parâmetros:
        nomes: arquivos wrfd<N>_<AAAAMMDDHH>.nc.
        manter: quantas rodadas.
    """
    rodadas = sorted({_rodada(nome) for nome in nomes}, reverse=True)[:manter]
    return sorted(nome for nome in nomes if _rodada(nome) in rodadas)


def a_apagar(pasta: Path, manter: int) -> list[Path]:
    """Os arquivos locais das rodadas além das `manter` mais recentes.

    Só arquivos no padrão wrfd<N>_<AAAAMMDDHH>.nc: nada mais da pasta é tocado.
    """
    return [caminho for rodada in modelo.listar_rodadas(pasta)[manter:] for caminho in rodada.arquivos]


# ---------------------------------------------------------------------------
# rsync
# ---------------------------------------------------------------------------

def _rsync(*argumentos: str, tempo_s: float = 120) -> str:
    """Roda o rsync (por SSH, se a origem for remota) e devolve a saída.

    Exceções:
        FalhaNaCopia: o rsync terminou com erro ou passou do tempo.
    """
    comando = ['rsync', '-e', _SSH, '--no-h', *argumentos]
    try:
        resultado = subprocess.run(comando, capture_output=True, text=True, timeout=tempo_s, check=False)
    except subprocess.TimeoutExpired as erro:
        raise FalhaNaCopia(f'rsync passou de {tempo_s:.0f} s') from erro
    except OSError as erro:
        raise FalhaNaCopia(f'rsync não pôde ser executado ({erro})') from erro
    if resultado.returncode != 0:
        raise FalhaNaCopia(f'rsync terminou com código {resultado.returncode}: {resultado.stderr.strip()[-300:]}')
    return resultado.stdout


def listar(origem: str) -> dict[str, tuple[int, str]]:
    """Os arquivos do WRF na origem (ver ler_listagem)."""
    return ler_listagem(_rsync('--list-only', origem))


def copiar(origem: str, destino: Path, nomes: list[str]) -> None:
    """Copia os arquivos (o rsync pula os que já estão iguais: mesmo tamanho e data).

    `-t` guarda a data de origem: é ela que faz o rsync reconhecer um arquivo já copiado.
    """
    with tempfile.NamedTemporaryFile('w', suffix='.txt') as lista:
        lista.write('\n'.join(nomes) + '\n')
        lista.flush()
        _rsync('-t', f'--files-from={lista.name}', '--timeout=600', origem, f'{destino}/',
               tempo_s=config.WRF_COPIA_TEMPO_S)


def conferir(caminhos: list[Path]) -> list[str]:
    """Lê o cabeçalho de cada arquivo; apaga os que não abrem.

    Retorna:
        As mensagens de erro (vazia se todos abriram).
    """
    erros = []
    for caminho in caminhos:
        try:
            modelo.cabecalho(caminho)
        except modelo.Indisponivel as erro:
            erros.append(str(erro))
            caminho.unlink(missing_ok=True)
    return erros


def sincronizar(origem: str, destino: Path, manter: int, espera_s: float) -> list[str]:
    """Um ciclo: lista duas vezes, copia as rodadas novas e estáveis, confere e apaga as velhas.

    Parâmetros:
        origem: 'usuario@servidor:/caminho/' (ou uma pasta local, nos testes).
        destino: a pasta do modelo.
        manter: quantas rodadas manter.
        espera_s: intervalo entre as duas listagens.

    Retorna:
        Os nomes que estão (ou já estavam) no destino depois da cópia.

    Exceções:
        FalhaNaCopia: SSH ou rsync falhou, ou um arquivo copiado não abre.
    """
    origem = origem.rstrip('/') + '/'
    destino.mkdir(parents=True, exist_ok=True)
    antes = listar(origem)
    time.sleep(espera_s)
    depois = listar(origem)
    if not depois:
        raise FalhaNaCopia(f'nenhum arquivo wrfd<N>_<AAAAMMDDHH>.nc em {origem}')
    prontos = estaveis(antes, depois)
    mudando = sorted(set(depois) - set(prontos))
    if mudando:
        log.info('ainda sendo gravados (ficam para a próxima): %s', ', '.join(mudando))
    nomes = escolher(prontos, manter)
    if nomes:
        copiar(origem, destino, nomes)
    erros = conferir([destino / nome for nome in nomes])
    for caminho in a_apagar(destino, manter):
        log.info('apagando rodada antiga: %s', caminho.name)
        caminho.unlink(missing_ok=True)
    if erros:
        raise FalhaNaCopia('arquivo copiado não abre (apagado; será copiado de novo): ' + '; '.join(erros))
    return nomes


def main() -> int:
    """Um ciclo de cópia, com trava; código de saída 1 se falhou (o systemd mostra como falha)."""
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    if not config.WRF_ORIGEM:
        log.error('VISA_WRF_ORIGEM não está no .env (ex.: usuario@servidor:/caminho/dos/netcdf/)')
        return 1
    trava_caminho = config.RAIZ / 'logs' / 'wrf.lock'
    trava_caminho.parent.mkdir(exist_ok=True)
    with open(trava_caminho, 'w') as trava:
        try:
            fcntl.flock(trava, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info('outra cópia já está rodando; nada a fazer')
            return 0
        inicio = time.monotonic()
        try:
            nomes = sincronizar(config.WRF_ORIGEM, config.MODELO_DIR, config.WRF_MANTER, config.WRF_ESPERA_S)
        except FalhaNaCopia as erro:
            log.error('%s', erro)
            return 1
    log.info('em dia (%.0f s): %s', time.monotonic() - inicio, ', '.join(nomes) or 'nenhum arquivo pronto')
    return 0


if __name__ == '__main__':
    sys.exit(main())
