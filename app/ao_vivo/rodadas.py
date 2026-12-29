# -*- coding: utf-8 -*-
"""Os 11 jogos da sala online. Uma jogada por resposta correta; sorteios, mapas e ganhos ficam no servidor."""
from __future__ import annotations

import math
import secrets
from typing import Any, Dict, List, Optional

JOGOS = [
    "Copa do Conhecimento", "Natal do Conhecimento", "Corrida do Saber", "Missão Espacial", "Ilha do Tesouro",
    "Safári da Memória", "Gincana Escolar", "Roleta do Saber", "Tiro ao Alvo", "Batalha Naval", "Campo Minado",
]
_SETORES = [5, 2, 3, 1, 4, 2, 3, 1, 4, 2, 3, 1]
_CASAS = list(range(25))
_PRESENTES = ["Saco vazio!", "Uma estrela de Natal!", "Duas estrelas de Natal!", "Três estrelas de Natal!"]


class RegraErro(ValueError):
    """Ação recusada pelas regras do jogo. O texto vai para a tela."""


def inteiro(valor: Any) -> bool:
    """Como Number.isInteger: 3.0 vale, True e "3" não."""
    if isinstance(valor, bool):
        return False
    return isinstance(valor, int) or (isinstance(valor, float) and valor.is_integer())


def _finito(valor: Any) -> bool:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return False
    return abs(valor) <= 1e308 and math.isfinite(valor)


def _ok(condicao: Any) -> None:
    if not condicao:
        raise RegraErro("Esta jogada não está disponível. Confira a tela.")


def _faixa(i: Any, n: int) -> bool:
    return inteiro(i) and 0 <= i < n


def _sortear(n: int) -> int:
    return secrets.randbelow(n)


def _misturar(itens: List[Any]) -> List[Any]:
    for i in range(len(itens) - 1, 0, -1):
        k = _sortear(i + 1)
        itens[k], itens[i] = itens[i], itens[k]
    return itens


def _perto(i: int) -> List[int]:
    return [v for v in _CASAS if v != i and abs(v % 5 - i % 5) <= 1 and abs(v // 5 - i // 5) <= 1]


def _criar_mapa(mar: bool, numero: int) -> Dict[str, Any]:
    if not mar:
        vizinhas = _misturar(_perto(12))
        fora = _misturar([i for i in _CASAS if i != 12 and i not in vizinhas])
        n = _sortear(3)
        return {"mapa": numero, "minas": vizinhas[:n] + fora[:5 - n], "feitas": [12]}
    frota: List[List[int]] = []
    for tamanho in (4, 3, 2):
        ocupadas = {v for navio in frota for v in navio}
        possiveis = []
        for i in _CASAS:
            for passo in (1, 5):
                if (i % 5 if passo == 1 else i // 5) + tamanho > 5:
                    continue
                casco = [i + k * passo for k in range(tamanho)]
                if not ocupadas.intersection(casco):
                    possiveis.append(casco)
        frota.append(possiveis[_sortear(len(possiveis))])
    return {"mapa": numero, "frota": frota, "feitas": []}


def _terminou(mapa: Dict[str, Any]) -> bool:
    feitas = mapa["feitas"]
    if "frota" in mapa:
        return all(v in feitas for navio in mapa["frota"] for v in navio)
    minas = mapa["minas"]
    return all(i in feitas for i in minas) or len([i for i in feitas if i not in minas]) == 20


def _pistas(mapa: Dict[str, Any]) -> Dict[str, Any]:
    """Só são projetadas as pistas e as casas já abertas."""
    feitas = mapa["feitas"]
    visiveis: Dict[str, Any] = {}
    dados = {"mapa": mapa["mapa"], "feitas": list(feitas), "visiveis": visiveis, "fim": _terminou(mapa), "contagem": 0}
    if "frota" in mapa:
        frota = mapa["frota"]
        resto = [i for navio in frota for i in navio if i not in feitas]
        dados["linhas"] = [sum(1 for v in resto if v // 5 == i) for i in range(5)]
        dados["colunas"] = [sum(1 for v in resto if v % 5 == i) for i in range(5)]
        dados["contagem"] = sum(1 for navio in frota if all(i in feitas for i in navio))
        for i in feitas:
            navio = next((n for n in frota if i in n), None)
            visiveis[str(i)] = "agua" if not navio else "afundou" if all(v in feitas for v in navio) else "navio"
    else:
        minas = mapa["minas"]
        for i in feitas:
            visiveis[str(i)] = -1 if i in minas else sum(1 for j in _perto(i) if j in minas)
        dados["contagem"] = sum(1 for i in feitas if i in minas)
    return dados


def preparar(jogo: int, jogador: Dict[str, Any]) -> None:
    turno = jogador["turno"] = {"revisao": 0, "open": -1, "picks": [], "reveal": jogo == 5, "pronto": False}
    if jogo == 0:
        turno["hidden"] = _sortear(3)
    elif jogo == 1:
        turno["hidden"] = _misturar([0, 1, 2, 3])
    elif jogo == 2:
        turno["hidden"] = _misturar([0, 2, 2])
    elif jogo == 4:
        turno["hidden"] = _misturar([1, 2, 4])
    elif jogo == 5:
        turno["hidden"] = _misturar(["🐒", "🐘", "🦁", "🐒", "🐘", "🦁"])
    elif jogo == 7:
        turno["hidden"] = _sortear(12)
    elif jogo >= 9:
        mapa = jogador.get("mapa")
        if not mapa or _terminou(mapa):
            jogador["mapa"] = _criar_mapa(jogo == 9, (mapa["mapa"] if mapa else 0) + 1)
    elif jogo == 6:
        _concluir(jogador, 1, "Uma casa adiante!")


def tela(jogo: int, jogador: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not jogador or not jogador.get("turno"):
        return None
    turno = jogador["turno"]
    saida = {**turno, "picks": list(turno["picks"])}
    if not turno["pronto"]:
        saida.pop("hidden", None)
        if jogo in (4, 5):
            saida["hidden"] = [
                valor if turno["reveal"] or i == turno["open"] or i in turno["picks"] else None
                for i, valor in enumerate(turno["hidden"])
            ]
    if jogo >= 9:
        saida["mapa"] = _pistas(jogador["mapa"])
    return saida


def _concluir(jogador: Dict[str, Any], estrelas: int, titulo: str, escolha: Optional[int] = None) -> None:
    turno = jogador["turno"]
    # Credite uma única vez. Rever uma animação ou recarregar o aparelho nunca entra aqui.
    _ok(not turno["pronto"])
    bonus = estrelas * jogador["valorEstrela"]
    turno.update(pronto=True, estrelas=estrelas, title=titulo, pick=escolha, bonus=bonus)
    jogador["bonus"] += bonus
    jogador["pontos"] += bonus
    jogador["estrelas"] += estrelas
    jogador["respostas"][-1].update(bonus=bonus, estrelas=estrelas, jogada=titulo)


def executar(jogo: int, jogador: Dict[str, Any], b: Dict[str, Any]) -> None:
    turno = jogador.get("turno")
    rev = b.get("rev")
    _ok(turno and not turno["pronto"] and inteiro(rev) and turno["revisao"] == rev)
    a, i = b.get("a"), b.get("i")
    if inteiro(i):
        i = int(i)

    def ganha(pontos: int, nome: str, escolha: Any = i) -> None:
        _concluir(jogador, pontos, nome, escolha)

    if jogo == 0:
        _ok(a == "chutar" and _faixa(i, 3))
        gol = turno["hidden"] != i
        ganha(3 if gol else 1, "Gooool!" if gol else "O goleiro defendeu!")
    elif jogo == 1:
        _ok(a == "gift" and _faixa(i, 4))
        ganha(turno["hidden"][i], _PRESENTES[turno["hidden"][i]])
    elif jogo == 2:
        if a == "safe":
            ganha(1, "Avanço seguro!", None)
        else:
            _ok(a == "turbo" and _faixa(i, 3))
            valor = turno["hidden"][i]
            ganha(valor, "Turbo ativado!" if valor else "Obstáculo na pista!")
    elif jogo == 3:
        pos = b.get("pos")
        _ok(a == "safe" or (a == "fuel" and _finito(pos) and 0 <= pos <= 100))
        turno["pos"] = 32 if a == "safe" else pos
        dist = abs(turno["pos"] - 50)
        nome = "Abastecimento seguro!" if a == "safe" else "Na mosca!" if dist <= 10 else "Decolagem autorizada!"
        ganha(3 if dist <= 10 else 2 if dist <= 30 else 1, nome, None)
    elif jogo == 4:
        if a == "keep":
            _ok(turno["open"] >= 0)
            ganha(turno["hidden"][turno["open"]], "Tesouro guardado!", turno["open"])
        else:
            _ok(a == "chest" and _faixa(i, 3) and turno["open"] != i)
            if turno["open"] < 0:
                turno["open"] = i
            else:
                ganha(turno["hidden"][i], "Tesouro trocado!")
    elif jogo == 5:
        if a == "flip":
            _ok(turno["reveal"])
            turno["reveal"] = False
        else:
            _ok(not turno["reveal"] and a == "pair" and _faixa(i, 6) and i not in turno["picks"])
            turno["picks"].append(i)
            if len(turno["picks"]) == 2:
                par = turno["hidden"][turno["picks"][0]] == turno["hidden"][i]
                ganha(3 if par else 1, "Par encontrado!" if par else "Animais diferentes!", None)
    elif jogo == 7:
        _ok(a == "roleta")
        setor = turno["hidden"]
        turno["graus"] = 1440 - setor * 30
        pontos = _SETORES[setor]
        ganha(pontos, "Prêmio máximo!" if pontos == 5 else f"A roleta marcou {pontos} ★", setor)
    elif jogo == 8:
        _ok(a in ("alvo", "alvo-centro"))
        x, y, cx, w, h = (b.get(k) for k in ("x", "y", "cx", "w", "h"))
        _ok(all(_finito(n) and 0 <= n <= 100 for n in (x, y, cx, w, h)) and w > 1 and h > 1)
        dx, dy = 100 * (x - cx) / w, 100 * (y - 50) / h
        r = math.hypot(dx, dy) * 3.2
        turno.update(tiroX=x, tiroY=y, alvoX=cx, noAlvoX=50 + dx, noAlvoY=50 + dy, atingiu=r <= 148)
        p = 5 if r <= 32 else 4 if r <= 61 else 3 if r <= 90 else 2 if r <= 119 else 1
        nome = "Fora do alvo!" if r > 148 else "Na mosca!" if p == 5 else "Anel externo!" if p == 1 else "Acertou o alvo!"
        ganha(p, nome, p)
    elif jogo in (9, 10):
        mapa, mar = jogador["mapa"], jogo == 9
        feitas = mapa["feitas"]
        _ok(a == ("navDisparo" if mar else "minaAbrir") and _faixa(i, 25) and i not in feitas)
        feitas.append(i)
        casa = f"{'ABCDE'[i // 5]}{1 + i % 5} · "
        if mar:
            navio = next((n for n in mapa["frota"] if i in n), None)
            afundou = bool(navio) and all(v in feitas for v in navio)
            turno["dpEfeito"] = "explosion" if navio else "splash"
            ganha(1 if not navio else 5 if afundou else 3,
                  casa + ("Água!" if not navio else "Navio afundado!" if afundou else "Navio atingido!"))
        else:
            mina = i in mapa["minas"]
            turno["dpEfeito"] = "explosion" if mina else "chime"
            ganha(1 if mina else 3, casa + ("Uma mina!" if mina else "Terreno seguro!"))
    else:
        _ok(False)
    turno["revisao"] += 1
