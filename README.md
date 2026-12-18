# cls.visa

**CLS Visa**: visualizador meteorológico para o meteorologista que acompanha o tráfego aéreo. Uma página web (Python/[NiceGUI](https://nicegui.io), mapa Leaflet) em que o tempo vem primeiro e o tráfego e o espaço aéreo são contexto.

É a reescrita em Python do antigo `visualizador.html`. **O servidor Python faz todo o trabalho**: consulta as fontes, reprojeta e filtra as imagens, calcula o impacto e os conflitos; o navegador só exibe o que recebe. As credenciais (chave da REDEMET, token do ciop-tracker, chave do Pusher) e o IP do GeoServer **nunca chegam ao navegador**.

O que a tela mostra:

- **observação**: radar (API da REDEMET, sem VPN, ou GeoServer interno, com VPN), satélite e raios (células `stsc` de 0,1°, cor pela idade), status dos radares;

- **previsão**: tempo severo previsto, camadas WIFS por nível de voo (turbulência, gelo, umidade, CB), vento em partículas e o **modelo WRF** (netCDF local, d1 ~18 km e d2 ~5 km: refletividade simulada, chuva, CAPE, nuvens, vento, temperatura, umidade e, experimentais, turbulência Ellrod TI1, gelo e chuva congelante);

- **contexto aeronáutico**: tráfego em tempo real (Pusher do DECEA), rota de um voo (ciop-tracker), status dos aeródromos, espaço aéreo (aerovias, FIR, TMA, áreas P/R/D, cartas ENRC);

- **FAB.ia**: aeródromos e TMAs afetados agora, aeronaves dentro de células, e os **conflitos previstos** (aeronaves em rota, FL100+, que vão cruzar um núcleo de tempestade nos próximos 30 min). Consultivo; cada alerta e o desfecho ficam registrados para avaliação;

- **sonda** (clique direito no mapa): tudo sobre um ponto (dBZ, raios por perto, tempo severo, perfil do vento, perfil previsto pelo WRF, aeródromo mais próximo);

- **animação** de satélite, radar e raios nas últimas 1–3 h, **modos de trabalho** (Convecção, Altitude, Terminal) e a **saúde dos dados** (idade de cada fonte, em verde/amarelo/vermelho).

Em segundo plano, o servidor roda as tarefas periódicas: uma conexão única com o Pusher para todos os usuários, o impacto e o FAB.ia 1x/min, os aeródromos a cada 10 min. Fora do servidor, um timer do systemd copia as rodadas do WRF do ICEA a cada 15 min.

## Arquivos

- `visa.sh` - orquestra tudo: instalar, rodar, iniciar/parar, serviço do systemd, estado, log, testes, cópia do WRF, rede, avaliação do FAB.ia
- `visa/` - o código Python, com **imports planos** (`import config`, não `from visa import config`); roda sempre da raiz:
  - `main.py`: o servidor, as rotas HTTP (proxy do radar, imagens da REDEMET e do WRF, GeoJSON do espaço aéreo) e as tarefas de fundo
  - fontes de dados (rede, sem tela): `redemet.py`, `radar.py`, `severo.py`, `raios.py`, `wifs.py`, `vento.py`, `aeronaves.py`, `aerodromos.py`, `rotas.py`, `espaco.py`, `modelo.py` (WRF, sem rede)
  - cálculo (sem tela): `impacto.py`, `previsao.py` (FAB.ia; também o relatório de avaliação), `sonda.py`, `animacao.py`, `saude.py`, `modos.py`, `desenho.py`
  - infraestrutura: `config.py` (endereços, parâmetros, `.env`), `cache.py`, `datas.py`, `geo.py`, `preferencias.py`, `sincroniza_wrf.py` (cópia do WRF), `baixa_espaco.py` (GeoJSONs do AIRAC), `rede.py` (verificador de rede, só biblioteca padrão)
  - tela: `interface.py` (monta a página), `camadas/` (uma classe por camada do mapa), `tela/` (uma classe por área da tela)
- `static/` - o JS e o CSS indispensáveis, servidos em `/static` (`aeronaves.js`, `camadas.js`, os `.css` e o plugin leaflet-velocity em `vendor/`)
- `test/` - testes (pytest); nenhum acessa a rede, `test_tela.py` monta a página sem navegador
- `data/espaco/` - GeoJSONs do espaço aéreo, baixados do DECEA a cada ciclo AIRAC (não versionados; veja `data/espaco/LEIAME.md`)
- `data/netcdf/` - rodadas do WRF, `wrfd<N>_<AAAAMMDDHH>.nc` (não versionadas; copiadas por `./visa.sh wrf`)
- `wifs/ventos/` - JSONs de vento do WIFS (não versionados)
- `.env` - credenciais e endereços (não versionado; modelo em `.env.exemplo`)
- `requirements.txt`, `requirements-dev.txt` - dependências, com versões fixas; `pyproject.toml` só configura o pytest e o ruff

Os caminhos de `static/`, `data/`, `wifs/` e `.env` são calculados a partir da raiz por `config.RAIZ`.

A documentação fica em `.doc/` (repositório git separado): `README.md` (o que cada arquivo faz e como os dados fluem), `DECISOES.md` (por que o código é assim: ler antes de "simplificar" algo que parece estranho), `GUIA_DE_MANUTENCAO.md` (rotina, convenções, receitas, armadilhas), `DUVIDAS_METEOROLOGISTA.md` (limiares ainda não validados) e o `CLAUDE.md`.

## Dependências

Python ≥ 3.13 e `bash`, `curl`; para a cópia do WRF, `rsync` e `ssh` (chave sem senha); para o serviço, systemd de usuário.

Pacotes Python em `requirements.txt` (nicegui, httpx, numpy, pillow, websockets, python-dotenv, netCDF4), num `.venv` na raiz. Para os testes, `requirements-dev.txt` (pytest, ruff).

Rede: a API da REDEMET e o Pusher/ciop-tracker do DECEA pela internet; o GeoServer da REDEMET (radar e raios alternativos, status dos radares, tempo severo, WIFS) só pela VPN. `./visa.sh rede` diz o que esta máquina alcança.

## Instalação

1. Clone o repo e instale:

   ```bash
   ./visa.sh instalar                # cria o .venv e instala requirements e requirements-dev
   ```

2. Copie `.env.exemplo` para `.env` e preencha: `VISA_SEGREDO_SESSAO`, `VISA_REDEMET_API_KEY`, `VISA_PUSHER_CHAVE`, `VISA_TRACKER_TOKEN`, `VISA_GEOSERVER_WMS`. Opcionais: `VISA_PORTA` (padrão 8090), `VISA_WRF_ORIGEM`/`VISA_WRF_MANTER` (cópia do WRF), `VISA_VENTO_DIR`, `VISA_MODELO_DIR`, `VISA_MAPA_FUNDO_URL`.

3. Baixe os GeoJSONs do espaço aéreo para `data/espaco/`: `./visa.sh espaco` (se o Cloudflare bloquear, `data/espaco/LEIAME.md`). Sem eles, as camadas vêm como imagem direto do GeoServer do DECEA.

4. Rode:

   ```bash
   ./visa.sh rodar                   # primeiro plano, http://localhost:8090
   ./visa.sh servico instalar        # ou: serviço do systemd, reinicia se cair e ao ligar a máquina
   ```

   Com o serviço instalado, `iniciar`/`parar`/`reiniciar`/`estado` passam a usá-lo; com `VISA_WRF_ORIGEM` no `.env`, ele instala também o timer da cópia do WRF (a cada 15 min). Sem o serviço, `./visa.sh iniciar` roda em segundo plano.

`./visa.sh estado` mostra se está rodando e respondendo, se há `.env`, vento, rodadas do WRF e espaço aéreo, e a última cópia do WRF.

## Saídas (`logs/`)

- `visa.log`, `visa.pid`: log e PID do servidor iniciado por `./visa.sh iniciar`;
- `wrf.log`: a cópia das rodadas do WRF;
- `previsao/AAAA-MM-DD.jsonl`: o registro do FAB.ia, cada conflito previsto e o que aconteceu depois (pasta em `VISA_PREVISAO_DIR`), entrada do `./visa.sh avaliar`.

Uma instância em outra porta tem os seus próprios arquivos (`visa.<porta>.log`, `visa.<porta>.pid`, `previsao.<porta>/`), para não misturar com a principal.

## Comandos

| Comando | O que faz |
|---|---|
| `./visa.sh instalar` | cria o `.venv` se faltar e instala as dependências |
| `./visa.sh rodar` | roda em primeiro plano (Ctrl+C para parar) |
| `./visa.sh iniciar` / `parar` / `reiniciar` | em segundo plano (ou pelo serviço, se instalado) |
| `./visa.sh servico instalar` / `remover` | serviço do systemd de usuário (e o timer do WRF) |
| `./visa.sh estado` | está rodando? responde? `.env`, vento, WRF e espaço aéreo presentes? |
| `./visa.sh log` | acompanha o log |
| `./visa.sh wrf` | copia as rodadas mais novas do WRF (`VISA_WRF_ORIGEM`, por SSH) e apaga as velhas |
| `./visa.sh rede` | quais serviços externos esta máquina alcança (DNS, TCP, TLS, HTTP), sem enviar credenciais |
| `./visa.sh avaliar [AAAA-MM-DD ...]` | FAB.ia: acertos e alarmes falsos dos conflitos previstos |
| `./visa.sh testar [-k nome]` | roda os testes |
| `./visa.sh verificar` | ruff + testes, antes de cada commit |

## Testes

```bash
./visa.sh verificar               # ou, separados:
.venv/bin/ruff check .
.venv/bin/python -m pytest
```

Para testar de ponta a ponta sem atrapalhar a instância principal (porta 8090):

```bash
VISA_PORTA=8091 ./visa.sh iniciar
VISA_PORTA=8091 ./visa.sh parar
```

Depois, apague só os arquivos dessa porta (`logs/visa.8091.*`, `logs/previsao.8091/`), nunca `logs/` inteiro.
