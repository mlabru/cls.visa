#!/usr/bin/env bash
# Centro Logístico de Simulação Meteorológica
# Copyright (c) 1995-2026, Instituto de Controle do Espaço Aéreo
#
# Orquestração do CLS Visa: instalar, rodar, parar, testar.
#
#   ./visa.sh <comando>        (pode ser chamado de qualquer pasta)
#
# Comandos:
#   instalar    instala as dependências no .venv (requirements e requirements-dev)
#   rodar       roda em primeiro plano (Ctrl+C para parar)
#   iniciar     roda em segundo plano; saída em logs/visa.log (outra porta: logs/visa.<porta>.log)
#   parar       para o que foi iniciado com "iniciar"
#   reiniciar   parar + iniciar
#   estado      está rodando? responde? .env, vento e espaço aéreo presentes?
#   log         acompanha o log (Ctrl+C para sair)
#   testar      roda os testes (argumentos extras vão para o pytest)
#   verificar   ruff + testes: rodar antes de cada commit
#   avaliar     FAB.ia: acertos e alarmes falsos dos conflitos previstos [AAAA-MM-DD ...]
#   espaco      baixa os GeoJSONs do espaço aéreo do DECEA (a cada AIRAC) [camadas ...]
#   wrf         copia as rodadas mais novas do WRF do diretório remoto (VISA_WRF_ORIGEM, por SSH)
#   rede        quais serviços externos esta máquina alcança (sem enviar credenciais)
#   servico     serviço do systemd (usuário): reinicia sozinho se cair e ao ligar a máquina
#                 ./visa.sh servico instalar | remover
#               Com o serviço instalado, iniciar/parar/reiniciar/estado passam a usá-lo.
#               Com VISA_WRF_ORIGEM no .env, instala também a cópia do WRF a cada 15 min.
#
# A porta vem de VISA_PORTA (ambiente ou .env); padrão 8090.
#
# O comando "ajuda" imprime o cabeçalho acima, da linha 2 até a linha "A porta vem de".

set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$RAIZ"                      # o NiceGUI grava .nicegui/ na pasta atual: sempre a raiz

PYTHON="$RAIZ/.venv/bin/python"
PASTA_LOGS="$RAIZ/logs"

# --- auxiliares --------------------------------------------------------------

# Mostra a mensagem de erro e encerra o script.
erro() { echo "erro: $*" >&2; exit 1; }

# Imprime a porta do servidor: VISA_PORTA do ambiente > VISA_PORTA do .env > 8090.
porta() {
    if [[ -n "${VISA_PORTA:-}" ]]; then echo "$VISA_PORTA"; return; fi
    local porta_do_env
    porta_do_env="$(grep -E '^VISA_PORTA=' .env 2>/dev/null | tail -1 | cut -d= -f2 | tr -d ' "'"'" || true)"
    echo "${porta_do_env:-8090}"
}

# Cada porta tem o seu PID, o seu log e os seus registros do FAB.ia: uma instância de teste
# (VISA_PORTA=8091) não se confunde com a principal nem mistura as estatísticas dela.
# A porta 8090 mantém os nomes sem sufixo.
SUFIXO=""; [[ "$(porta)" == 8090 ]] || SUFIXO=".$(porta)"
ARQUIVO_PID="$PASTA_LOGS/visa$SUFIXO.pid"
ARQUIVO_LOG="$PASTA_LOGS/visa$SUFIXO.log"
export VISA_PREVISAO_DIR="${VISA_PREVISAO_DIR:-$PASTA_LOGS/previsao$SUFIXO}"

# Encerram o script com uma explicação se faltar o .venv ou o .env.
exige_venv() { [[ -x "$PYTHON" ]] || erro ".venv não encontrado em $RAIZ (crie com: python3 -m venv .venv)"; }
exige_env()  { [[ -f .env ]]  || erro ".env não encontrado (copie .env.exemplo para .env e preencha)"; }

# Imprime o PID se o servidor iniciado por este script ainda estiver rodando; senão, apaga o
# arquivo de PID e falha (código 1).
pid_ativo() {
    [[ -f "$ARQUIVO_PID" ]] || return 1
    local pid; pid="$(cat "$ARQUIVO_PID")"
    # confere se o PID ainda é o nosso (o sistema reaproveita números de processo)
    if kill -0 "$pid" 2>/dev/null && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q 'visa/main.py'; then
        echo "$pid"; return 0
    fi
    rm -f "$ARQUIVO_PID"; return 1
}

# Sucesso se o servidor responde por HTTP na porta (espera até 3 s).
responde() { curl -s -o /dev/null --max-time 3 "http://localhost:$(porta)/"; }

# Serviço do systemd (de usuário, sem sudo). Só para a porta principal: as instâncias de teste
# (VISA_PORTA=8091) continuam com "iniciar"/"parar".
SERVICO="cls-visa"
ARQUIVO_SERVICO="$HOME/.config/systemd/user/$SERVICO.service"
SERVICO_WRF="cls-visa-wrf"
ARQUIVO_SERVICO_WRF="$HOME/.config/systemd/user/$SERVICO_WRF.service"
ARQUIVO_TIMER_WRF="$HOME/.config/systemd/user/$SERVICO_WRF.timer"
ARQUIVO_LOG_WRF="$PASTA_LOGS/wrf.log"

# Sucesso se o .env tem VISA_WRF_ORIGEM preenchida (cópia automática do WRF).
com_wrf() { grep -qE '^VISA_WRF_ORIGEM=.+' .env 2>/dev/null; }

# Sucesso se o serviço está instalado e esta é a porta principal (8090).
com_servico() { [[ -z "$SUFIXO" && -f "$ARQUIVO_SERVICO" ]]; }

# --- comandos ----------------------------------------------------------------

# instalar: cria o .venv se faltar e instala requirements.txt e requirements-dev.txt.
instalar() {
    [[ -x "$PYTHON" ]] || python3 -m venv .venv
    "$PYTHON" -m pip install -r requirements.txt -r requirements-dev.txt
}

# rodar: roda em primeiro plano; o script vira o servidor (exec), Ctrl+C para.
rodar() {
    exige_venv; exige_env
    echo "CLS Visa em http://localhost:$(porta)  (Ctrl+C para parar)"
    exec "$PYTHON" visa/main.py
}

# iniciar: roda em segundo plano, grava o PID e espera até 20 s o servidor responder.
iniciar() {
    exige_venv; exige_env
    if com_servico; then
        systemctl --user start "$SERVICO"
        for _ in $(seq 20); do responde && { echo "rodando em http://localhost:$(porta) (serviço $SERVICO)"; return 0; }; sleep 1; done
        echo "aviso: serviço iniciado, mas ainda não responde; veja: ./visa.sh log"; return 0
    fi
    local pid
    if pid="$(pid_ativo)"; then echo "já está rodando (PID $pid)"; return 0; fi
    mkdir -p "$PASTA_LOGS"
    nohup "$PYTHON" visa/main.py >> "$ARQUIVO_LOG" 2>&1 &
    echo $! > "$ARQUIVO_PID"
    for _ in $(seq 20); do
        if responde; then echo "rodando em http://localhost:$(porta) (PID $(cat "$ARQUIVO_PID"))"; return 0; fi
        pid_ativo > /dev/null || { tail -20 "$ARQUIVO_LOG"; erro "o servidor terminou ao iniciar (veja acima ou em $ARQUIVO_LOG)"; }
        sleep 1
    done
    echo "aviso: iniciado (PID $(cat "$ARQUIVO_PID")), mas ainda não responde; veja: ./visa.sh log"
}

# parar: pede para encerrar (SIGTERM), espera até 10 s e, se preciso, força (SIGKILL).
parar() {
    if com_servico; then systemctl --user stop "$SERVICO"; echo "parado (serviço $SERVICO)"; return 0; fi
    local pid
    if ! pid="$(pid_ativo)"; then echo "não está rodando"; return 0; fi
    kill "$pid"
    for _ in $(seq 10); do
        kill -0 "$pid" 2>/dev/null || { rm -f "$ARQUIVO_PID"; echo "parado"; return 0; }
        sleep 1
    done
    kill -9 "$pid" 2>/dev/null || true
    rm -f "$ARQUIVO_PID"; echo "parado à força (não respondeu em 10 s)"
}

# estado: processo, porta, .env e quantos arquivos de vento e de espaço aéreo existem.
estado() {
    local pid
    if com_servico; then
        echo "processo:      serviço $SERVICO $(systemctl --user is-active "$SERVICO" 2>/dev/null || true)" \
             "(ao ligar: $(systemctl --user is-enabled "$SERVICO" 2>/dev/null || true);" \
             "sem sessão aberta: $(loginctl show-user "$USER" -p Linger --value 2>/dev/null | sed 's/yes/sim/;s/no/NÃO/'))"
    elif pid="$(pid_ativo)"; then
        echo "processo:      rodando (PID $pid)"
    else
        echo "processo:      parado (ou iniciado fora deste script)"
    fi
    if responde; then echo "porta $(porta):    responde"; else echo "porta $(porta):    não responde"; fi
    if [[ -f .env ]]; then echo ".env:          ok"; else echo ".env:          AUSENTE"; fi
    # `|| true`: sem a pasta, o find falha e, com pipefail, encerraria o script aqui
    local arquivos_vento arquivos_espaco
    arquivos_vento="$(find wifs/ventos -name '*.json' 2>/dev/null | wc -l || true)"
    echo "vento:         $arquivos_vento arquivos em wifs/ventos/"
    if [[ -f "$ARQUIVO_TIMER_WRF" ]]; then
        echo "cópia do WRF:  timer $(systemctl --user is-active "$SERVICO_WRF.timer" 2>/dev/null || true);" \
             "última: $(systemctl --user show "$SERVICO_WRF" -p Result --value 2>/dev/null | sed 's/success/ok/')" \
             "— $(tail -1 "$ARQUIVO_LOG_WRF" 2>/dev/null | cut -c1-120)"
    elif com_wrf; then
        echo "cópia do WRF:  VISA_WRF_ORIGEM definida, mas sem timer (./visa.sh servico instalar)"
    fi
    echo "modelo WRF:    $(find "${VISA_MODELO_DIR:-data/netcdf}" -maxdepth 1 -name 'wrfd*_*.nc' 2>/dev/null | sed 's/.*_//;s/\.nc//' | sort -u | tr '\n' ' ' || true)"
    arquivos_espaco="$(find data/espaco -maxdepth 1 -name '*.geojson' 2>/dev/null | wc -l || true)"
    echo "espaço aéreo:  $arquivos_espaco de 9 GeoJSONs em data/espaco/ (atualizar a cada AIRAC: ./visa.sh espaco)"
}

# log: mostra as últimas 50 linhas do log desta porta e continua acompanhando.
log() { [[ -f "$ARQUIVO_LOG" ]] || erro "sem log ainda ($ARQUIVO_LOG)"; tail -n 50 -f "$ARQUIVO_LOG"; }

# testar: pytest; os argumentos extras (ex.: -k nome) vão direto para ele.
testar() { exige_venv; "$PYTHON" -m pytest "$@"; }

# verificar: ruff + testes, o que tem de passar antes de cada commit.
verificar() {
    exige_venv
    echo "== ruff";   "$RAIZ/.venv/bin/ruff" check .
    echo "== testes"; "$PYTHON" -m pytest
}

# avaliar: relatório do FAB.ia (visa/previsao.py como script); argumentos = datas AAAA-MM-DD.
avaliar() { exige_venv; exige_env; "$PYTHON" visa/previsao.py "$@"; }

# wrf: um ciclo da cópia das rodadas do WRF (visa/sincroniza_wrf.py); saída também em logs/wrf.log.
wrf() {
    exige_venv; exige_env
    mkdir -p "$PASTA_LOGS"
    "$PYTHON" visa/sincroniza_wrf.py 2>&1 | tee -a "$ARQUIVO_LOG_WRF"
    return "${PIPESTATUS[0]}"
}

# espaco: baixa os GeoJSONs do espaço aéreo (visa/baixa_espaco.py); argumentos = chaves das camadas.
espaco() { exige_venv; "$PYTHON" visa/baixa_espaco.py "$@"; }

# rede: testa DNS, TCP, TLS e HTTP de cada serviço externo; só a biblioteca padrão (roda sem .venv).
rede() { if [[ -x "$PYTHON" ]]; then "$PYTHON" visa/rede.py; else python3 visa/rede.py; fi; }

# servico instalar: grava a unidade do systemd (usuário), liga ao iniciar a máquina e inicia.
# A saída vai para o mesmo logs/visa.log de "iniciar"; Restart=always reinicia em 10 s se cair.
# servico remover: para, desliga e apaga a unidade.
servico() {
    [[ -z "$SUFIXO" ]] || erro "o serviço é só para a porta 8090 (instâncias de teste: iniciar/parar)"
    case "${1:-}" in
        instalar)
            exige_venv; exige_env
            if pid_ativo > /dev/null; then parar; fi       # o que foi iniciado à mão sai de cena
            mkdir -p "$(dirname "$ARQUIVO_SERVICO")" "$PASTA_LOGS"
            cat > "$ARQUIVO_SERVICO" <<FIM
# Gerado por ./visa.sh servico instalar — não editar à mão (rode de novo o comando).
[Unit]
Description=CLS Visa (visualizador meteorológico)
After=network-online.target
RequiresMountsFor=$RAIZ

[Service]
WorkingDirectory=$RAIZ
Environment=VISA_PREVISAO_DIR=$PASTA_LOGS/previsao
ExecStart=$PYTHON $RAIZ/visa/main.py
StandardOutput=append:$ARQUIVO_LOG
StandardError=append:$ARQUIVO_LOG
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
FIM
            systemctl --user daemon-reload
            systemctl --user enable --now "$SERVICO"
            # Sem "linger", o serviço só roda enquanto houver uma sessão aberta deste usuário.
            if [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != yes ]]; then
                loginctl enable-linger "$USER" 2>/dev/null \
                    || echo "aviso: para rodar sem sessão aberta (e ao ligar a máquina), rode: sudo loginctl enable-linger $USER"
            fi
            echo "serviço $SERVICO instalado e iniciado; log em $ARQUIVO_LOG"
            if com_wrf; then
                # Cópia do WRF: um serviço de uma vez (oneshot) e um timer que o chama a cada 15 min.
                # O systemd não começa uma cópia enquanto a anterior ainda está rodando.
                cat > "$ARQUIVO_SERVICO_WRF" <<FIM
# Gerado por ./visa.sh servico instalar — não editar à mão.
[Unit]
Description=CLS Visa: cópia das rodadas do WRF
RequiresMountsFor=$RAIZ

[Service]
Type=oneshot
WorkingDirectory=$RAIZ
ExecStart=$PYTHON $RAIZ/visa/sincroniza_wrf.py
StandardOutput=append:$ARQUIVO_LOG_WRF
StandardError=append:$ARQUIVO_LOG_WRF
FIM
                cat > "$ARQUIVO_TIMER_WRF" <<FIM
# Gerado por ./visa.sh servico instalar — não editar à mão.
[Unit]
Description=CLS Visa: cópia do WRF a cada 15 min

[Timer]
OnBootSec=2min
OnUnitInactiveSec=15min
Persistent=true

[Install]
WantedBy=timers.target
FIM
                systemctl --user daemon-reload
                systemctl --user enable --now "$SERVICO_WRF.timer"
                echo "cópia do WRF a cada 15 min; log em $ARQUIVO_LOG_WRF"
            fi ;;
        remover)
            [[ -f "$ARQUIVO_SERVICO" ]] || { echo "serviço não instalado"; return 0; }
            systemctl --user disable --now "$SERVICO" || true
            systemctl --user disable --now "$SERVICO_WRF.timer" 2>/dev/null || true
            rm -f "$ARQUIVO_SERVICO" "$ARQUIVO_SERVICO_WRF" "$ARQUIVO_TIMER_WRF"; systemctl --user daemon-reload
            echo "serviço removido" ;;
        *) erro "uso: ./visa.sh servico instalar | remover" ;;
    esac
}

# ajuda: imprime o cabeçalho deste arquivo (da linha 2 até "A porta vem de") sem o "# " do começo.
ajuda() { sed -n '2,/^# A porta vem de/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

# --- despacho ----------------------------------------------------------------

comando="${1:-ajuda}"; shift || true
case "$comando" in
    instalar|rodar|iniciar|parar|estado|log|testar|verificar|avaliar|espaco|wrf|rede|servico|ajuda) "$comando" "$@" ;;
    reiniciar) parar; iniciar ;;
    -h|--help) ajuda ;;
    *) ajuda; erro "comando desconhecido: $comando" ;;
esac
