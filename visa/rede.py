"""
Centro Logístico de Simulação Meteorológica
Copyright (c) 1995-2026, Instituto de Controle do Espaço Aéreo

Verificador de rede: quais serviços externos do CLS Visa esta máquina alcança.

Para comparar redes (ex.: de casa e de dentro do ICEA), rode nas duas e compare as tabelas:

    ./visa.sh rede              (ou: python3 visa/rede.py — só a biblioteca padrão, sem .venv)

Para cada serviço, testa em ordem: o nome (DNS), a conexão (TCP), o TLS (HTTPS) e um pedido
HTTP. Qualquer resposta HTTP, mesmo 401/403/404, quer dizer que a REDE chega lá: o erro seria
de credencial ou de caminho, não de rede.

NENHUMA credencial é enviada (nem a api_key da REDEMET, nem o token do tracker): os pedidos
vão sem chave. Assim o teste não gasta a cota da chave e pode ser mostrado a qualquer pessoa.

Respeita HTTPS_PROXY / HTTP_PROXY do ambiente (proxy da rede), e diz se havia um.
"""
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

TEMPO_S = 8


@dataclass(frozen=True)
class Servico:
    """Um serviço a testar.

    Atributos:
        nome: como aparece na tabela.
        host, porta: onde conectar.
        url: o pedido HTTP de teste (sem credencial).
        quem: quem precisa alcançá-lo ('servidor' do CLS Visa ou 'navegador' dos usuários).
    """
    nome: str
    host: str
    porta: int
    url: str
    quem: str


SERVICOS = [
    Servico('API da REDEMET', 'api-redemet.decea.mil.br', 443,
            'https://api-redemet.decea.mil.br/aerodromos/status', 'servidor'),
    Servico('Imagens da REDEMET', 'estatico-redemet.decea.mil.br', 443,
            'https://estatico-redemet.decea.mil.br/', 'servidor'),
    Servico('GeoServer interno REDEMET', '10.228.12.167', 8080,
            'http://10.228.12.167:8080/geoserver/redemet/wms?service=WMS&request=GetCapabilities', 'servidor'),
    Servico('ciop-tracker (DECEA)', 'api.decea.mil.br', 443,
            'https://api.decea.mil.br/ciop-tracker/broadcasting/auth', 'servidor'),
    Servico('Pusher (tráfego, DECEA)', 'push.decea.mil.br', 443,
            'https://push.decea.mil.br/app/teste?protocol=7', 'servidor'),
    Servico('GeoServer AISWEB (DECEA)', 'geoaisweb.decea.mil.br', 443,
            'https://geoaisweb.decea.mil.br/geoserver/ICA/wms?service=WMS&request=GetCapabilities', 'navegador'),
    Servico('Mapa de fundo (Esri)', 'server.arcgisonline.com', 443,
            'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/4/9/5',
            'navegador'),
]


def _proxy() -> str:
    """O proxy configurado no ambiente ('' se nenhum)."""
    for nome in ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy'):
        if os.environ.get(nome):
            return os.environ[nome]
    return ''


def _contexto_tolerante() -> ssl.SSLContext:
    """Contexto TLS sem o modo estrito que o Python 3.13 liga por padrão.

    A inspeção TLS da rede do ICEA reassina os certificados com uma CA própria cujos certificados
    não têm a extensão Authority Key Identifier. O modo estrito rejeita isso; os navegadores e o
    OpenSSL aceitam. A cadeia continua sendo verificada contra as CAs instaladas na máquina.
    """
    contexto = ssl.create_default_context()
    contexto.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return contexto


def _emissor(conexao: ssl.SSLSocket) -> str:
    """O nome (CN, ou O) de quem emitiu o certificado recebido."""
    campos = dict(par for rdn in conexao.getpeercert().get('issuer', ()) for par in rdn)
    return campos.get('commonName') or campos.get('organizationName', '?')


def testar(servico: Servico) -> tuple[str, str]:
    """Testa um serviço por etapas.

    Retorna:
        (resultado curto, detalhe). Resultado: 'ALCANÇA', 'DNS falhou', 'TCP falhou',
        'TLS falhou' ou 'HTTP falhou'.
    """
    try:
        endereco = socket.getaddrinfo(servico.host, servico.porta, type=socket.SOCK_STREAM)[0][4][0]
    except OSError as erro:
        return 'DNS falhou', str(erro)
    contexto, aviso = None, ''      # contexto None: o padrão do urllib (estrito)
    if not _proxy():        # com proxy, a conexão direta pode ser bloqueada e o proxy ainda passar
        try:
            inicio = time.monotonic()
            with socket.create_connection((endereco, servico.porta), timeout=TEMPO_S) as conexao:
                tcp_ms = (time.monotonic() - inicio) * 1000
                if servico.url.startswith('https'):
                    try:
                        with ssl.create_default_context().wrap_socket(conexao, server_hostname=servico.host):
                            pass
                    except ssl.SSLCertVerificationError as erro:
                        if 'Authority Key Identifier' not in str(erro):
                            return 'TLS falhou', f'{endereco}: {erro}'
                        try:            # caso conhecido: inspeção TLS da rede (ver _contexto_tolerante)
                            contexto = _contexto_tolerante()
                            with socket.create_connection((endereco, servico.porta), timeout=TEMPO_S) as nova, \
                                    contexto.wrap_socket(nova, server_hostname=servico.host) as tls:
                                aviso = (f' · certificado reemitido por "{_emissor(tls)}" (inspeção TLS da rede;'
                                         ' sem AKI: o Python 3.13 estrito rejeita, navegadores aceitam)')
                        except (OSError, ssl.SSLError):
                            return 'TLS falhou', f'{endereco}: {erro}'
                    except (OSError, ssl.SSLError) as erro:
                        return 'TLS falhou', f'{endereco}: {erro}'
        except OSError as erro:
            return 'TCP falhou', f'{endereco}:{servico.porta}: {erro}'
    else:
        tcp_ms = None
    pedido = urllib.request.Request(servico.url, headers={'User-Agent': 'cls-visa-verificador-de-rede'})
    try:
        with urllib.request.urlopen(pedido, timeout=TEMPO_S, context=contexto) as resposta:
            codigo, servidor = resposta.status, resposta.headers.get('Server', '')
    except urllib.error.HTTPError as erro:       # respondeu com erro HTTP: a rede chega lá
        codigo, servidor = erro.code, erro.headers.get('Server', '')
    except (urllib.error.URLError, OSError) as erro:
        return 'HTTP falhou', f'{endereco}: {getattr(erro, "reason", erro)}'
    detalhe = f'{endereco} · HTTP {codigo}'
    if tcp_ms is not None:
        detalhe += f' · {tcp_ms:.0f} ms'
    if 'cloudflare' in servidor.lower() and codigo == 403:
        detalhe += ' · Cloudflare barra programas (esperado; o navegador passa)'
    detalhe += aviso
    return 'ALCANÇA', detalhe


def main() -> int:
    """Testa todos os serviços e imprime a tabela; código de saída 1 se algum não for alcançado."""
    print(f'máquina: {socket.gethostname()} · proxy: {_proxy() or "nenhum"}')
    print(f'{"serviço":28} {"quem usa":10} {"resultado":12} detalhe')
    falhas = 0
    for servico in SERVICOS:
        resultado, detalhe = testar(servico)
        falhas += resultado != 'ALCANÇA'
        print(f'{servico.nome:28} {servico.quem:10} {resultado:12} {detalhe}')
    print('\n"servidor": a máquina onde o CLS Visa roda precisa alcançar. "navegador": as máquinas dos'
          '\nusuários precisam (rode o teste numa delas também). Nenhuma credencial foi enviada.')
    return 1 if falhas else 0


if __name__ == '__main__':
    sys.exit(main())
