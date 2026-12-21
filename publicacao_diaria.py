"""Garante que cada canal recebe a publicação no máximo uma vez por dia (Lisboa).

O estado vive em artefactos do GitHub Actions, um por conteúdo, canal e dia:
    publicado-<conteudo>-<canal>-<AAAA-MM-DD>

Os scripts de envio chamam marcar_publicado() (ou escrevem o mesmo ficheiro, no
caso do send_whatsapp.js) assim que a PRIMEIRA mensagem sai; o workflow guarda
esse ficheiro como artefacto, mesmo que o resto da execução falhe.

Uso no workflow (só biblioteca padrão; corre antes do pip install):
    python publicacao_diaria.py meditacao|versiculo
Escreve em GITHUB_OUTPUT: dia, telegram, whatsapp e algum ("true" = por publicar).
Execuções agendadas pelo GitHub só publicam dentro de JANELAS: chegam com horas de
atraso e, de madrugada, ocupariam o lugar da publicação à hora certa.
Se a API não responder, sai com erro: antes não publicar do que repetir.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from zoneinfo import ZoneInfo

FUSO = ZoneInfo("Europe/Lisbon")
CONTEUDOS = ("meditacao", "versiculo")
CANAIS = ("telegram", "whatsapp")
# Início (inclusive) e fim (exclusive), na hora local indicada.
JANELAS = {
    "meditacao": (ZoneInfo("Atlantic/Azores"), datetime.time(7, 13), datetime.time(21, 0)),
    "versiculo": (ZoneInfo("Atlantic/Azores"), datetime.time(8, 0), datetime.time(21, 0)),
}
MAX_TENTATIVAS = 3
ESPERA_ENTRE_TENTATIVAS_S = 5


def nome_marcador(conteudo: str, canal: str, dia: datetime.date) -> str:
    return f"publicado-{conteudo}-{canal}-{dia.isoformat()}"


def dentro_da_janela(conteudo: str, agora: datetime.datetime) -> bool:
    """`agora` tem de incluir fuso horário."""
    fuso, inicio, fim = JANELAS[conteudo]
    return inicio <= agora.astimezone(fuso).time() < fim


def marcar_publicado(canal: str, pasta: Path = Path(".")) -> None:
    """Regista que já saiu pelo menos uma mensagem para o canal."""
    agora = datetime.datetime.now(datetime.timezone.utc).isoformat()
    (pasta / f"publicado_{canal}.txt").write_text(agora + "\n", encoding="utf-8")


def telegram_ja_publicado() -> bool:
    """True quando o workflow indica que o Telegram já recebeu a publicação de hoje."""
    return os.getenv("TELEGRAM_JA_PUBLICADO") == "1"


def artefacto_existe(nome: str) -> bool:
    """Consulta a API do GitHub; lança se não houver resposta válida."""
    api = os.getenv("GITHUB_API_URL", "https://api.github.com")
    url = (f"{api}/repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts?"
           + urllib.parse.urlencode({"name": nome, "per_page": 1}))
    pedido = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
        "Accept": "application/vnd.github+json",
    })
    for tentativa in range(1, MAX_TENTATIVAS + 1):
        try:
            with urllib.request.urlopen(pedido, timeout=15) as resposta:
                return int(json.load(resposta)["total_count"]) > 0
        except (OSError, ValueError, KeyError) as e:  # URLError é um OSError
            print(f"Falha ao consultar {nome} (tentativa {tentativa}/{MAX_TENTATIVAS}): {e}")
            if tentativa == MAX_TENTATIVAS:
                raise
            time.sleep(ESPERA_ENTRE_TENTATIVAS_S)
    raise AssertionError("inalcançável")


def canais_por_publicar(conteudo: str, dia: datetime.date,
                        existe: Callable[[str], bool] = artefacto_existe) -> dict[str, bool]:
    return {canal: not existe(nome_marcador(conteudo, canal, dia)) for canal in CANAIS}


def escrever_saidas(dia: datetime.date, pendentes: dict[str, bool]) -> None:
    saidas = {"dia": dia.isoformat(), "algum": any(pendentes.values()), **pendentes}
    destino = os.getenv("GITHUB_OUTPUT")
    if destino:
        with open(destino, "a", encoding="utf-8") as f:
            f.writelines(f"{chave}={str(valor).lower()}\n" for chave, valor in saidas.items())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("conteudo", choices=CONTEUDOS)
    args = parser.parse_args(argv)

    agora = datetime.datetime.now(FUSO)
    dia = agora.date()
    if os.getenv("GITHUB_EVENT_NAME") == "schedule" and not dentro_da_janela(args.conteudo, agora):
        fuso, inicio, fim = JANELAS[args.conteudo]
        print(f"::notice::Execução agendada fora da janela {inicio:%H:%M}-{fim:%H:%M} ({fuso.key}); não publica nada.")
        escrever_saidas(dia, dict.fromkeys(CANAIS, False))
        return 0

    try:
        pendentes = canais_por_publicar(args.conteudo, dia)
    except (OSError, ValueError, KeyError) as e:
        print(f"::error::Não foi possível confirmar se já houve publicação hoje ({e}); nada será publicado.")
        return 1

    for canal, pendente in pendentes.items():
        print(f"{dia} | {args.conteudo} | {canal}: {'por publicar' if pendente else 'já publicado hoje'}")
    if not any(pendentes.values()):
        print("::notice::A publicação de hoje já foi feita; esta execução não publica nada.")

    escrever_saidas(dia, pendentes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
