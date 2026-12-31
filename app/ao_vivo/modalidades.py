# -*- coding: utf-8 -*-
"""Bingo, quizzes, Rumo ao Milhão e Expedição na sala online.

O estado mutável fica em `SalaNova.dados`, no mesmo formato gravado no Redis pela sala antiga.
As questões do Milhão são cortadas no início da partida; o corte fica em `dados["rodada"]`,
porque a lista no Redis não muda depois da criação.
"""
from __future__ import annotations

import json
import math
import re
import secrets
import unicodedata
from typing import Any, Callable, Dict, List, Optional

from app.ao_vivo.motor import LETRAS, MAX_JOGADORES, _linha_csv, _presentes, _questao_publica, limpar_nome, relogio
from app.ao_vivo.rodadas import RegraErro, inteiro
from app.ao_vivo.seguranca import novo_id

CASAS = "ABCDEFGHI"
JOGOS_NOVOS = [
    "Bingo dos Descritores", "Quiz Relâmpago", "Duelo de Saberes", "Rumo ao Milhão", "Expedição do Saber",
]
_MODELO_BINGO = re.compile(r"BINGO-D(1[4-9]|20)-[A-I]$")


def exigir(condicao: Any, mensagem: str) -> None:
    if not condicao:
        raise RegraErro(mensagem)


def _arredondar(valor: float) -> int:
    return math.floor(valor + 0.5)


def _numero(i: int, letra: Optional[str]) -> Optional[int]:
    if not letra or letra not in LETRAS:
        return None
    return 4 * i + LETRAS.index(letra) + 1


def embaralhar(xs: List[Any]) -> List[Any]:
    a = list(xs)
    for i in range(len(a) - 1, 0, -1):
        j = secrets.randbelow(i + 1)
        a[i], a[j] = a[j], a[i]
    return a


def _normal(valor: Any) -> str:
    return " ".join(unicodedata.normalize("NFC", str(valor or "")).split()).lower()


def unicas_milhao(lista: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    usados, textos, saida = set(), set(), []
    for q in lista:
        ident = _normal(q.get("id"))
        chave = _normal(" ".join([str(q.get("texto") or ""), str(q.get("enunciado") or "")]))
        if (ident and ident in usados) or (chave and chave in textos):
            continue
        if ident:
            usados.add(ident)
        if chave:
            textos.add(chave)
        saida.append(q)
    return saida


def _ficha(q: Dict[str, Any], ordem: Optional[List[int]] = None) -> Dict[str, Any]:
    publica = _questao_publica(q)
    publica["modeloBingo"] = bool(_MODELO_BINGO.fullmatch(str(q.get("id") or "")))
    if ordem:
        publica["alternativas"] = [q["alternativas"][i] for i in ordem]
        imgs = q.get("imagensAlternativas") or []
        if imgs:
            publica["imagensAlternativas"] = [imgs[i] for i in ordem]
    return publica


class SalaNova:
    def __init__(self, dados: Dict[str, Any], questoes: List[Dict[str, Any]], agora: Callable[[], int] = relogio):
        self.dados = dados
        self.agora = agora
        limite = dados.get("rodada") or 0
        self.questoes = list(questoes)[:limite] if limite else list(questoes)

    @classmethod
    def nova(cls, codigo: Any, questoes: Any, segundos: Any, titulo: Any = None, jogo: Any = 11,
             duracao_jogo: Any = 25, valor_estrela: Any = 10, agora: Callable[[], int] = relogio,
             por_pessoa: Any = None) -> "SalaNova":
        exigir(isinstance(codigo, str) and codigo.strip(), "Informe o PIN da sala.")
        exigir(inteiro(jogo) and 11 <= jogo <= 15, "Selecione um jogo disponível.")
        exigir(inteiro(segundos) and 5 <= segundos <= 300,
               "O tempo por questão deve ser um número inteiro de 5 a 300 segundos.")
        exigir(inteiro(valor_estrela) and valor_estrela in (5, 10, 15, 20), "Escolha 5, 10, 15 ou 20 pontos por estrela.")
        exigir(isinstance(questoes, list) and questoes, "Escolha as questões da sala.")
        if jogo == 14:
            questoes = unicas_milhao(list(questoes))
        exigir(1 <= len(questoes) <= 40, "Escolha de 1 a 40 questões para a sala.")
        if jogo == 11:
            exigir(len(questoes) == 9 and all(isinstance(q, dict) and len(q.get("alternativas") or []) == 4 for q in questoes),
                   "O bingo precisa de nove questões, cada uma com quatro alternativas.")
        for q in questoes:
            opcoes = q.get("alternativas") if isinstance(q, dict) else None
            gabarito = q.get("gabarito") if isinstance(q, dict) else None
            exigir(isinstance(opcoes, list) and 2 <= len(opcoes) <= 5 and isinstance(gabarito, str)
                   and len(gabarito) == 1 and gabarito in LETRAS[:len(opcoes)],
                   "Confira as alternativas e o gabarito das questões.")
        n = por_pessoa if por_pessoa is not None else min(40, len(questoes))
        if jogo == 14:
            exigir(inteiro(n) and 1 <= n <= 40, "Escolha de 1 a 40 questões por participante.")
        dados = {
            "codigo": codigo.strip(),
            "titulo": (titulo.strip() if isinstance(titulo, str) else "") or JOGOS_NOVOS[int(jogo) - 11],
            "segundos": int(segundos), "jogo": int(jogo), "duracaoJogo": 0,
            "valorEstrela": int(valor_estrela), "jogadores": {}, "fase": "espera", "indice": -1,
            "inicio": 0, "prazo": 0, "respondidas": 0, "contagens": [], "fechado": False,
            "destaques": [], "habilitados": 0, "comecou": 0,
            "porPessoa": int(n) if jogo == 14 else 0, "sorteados": [], "bolas": [], "esgotou": False,
            "limitesBingo": [], "times": [{"nome": "Sol", "membros": 0, "acertos": 0, "taxa": 0, "vitorias": 0},
                                          {"nome": "Lua", "membros": 0, "acertos": 0, "taxa": 0, "vitorias": 0}]
            if jogo == 13 else [],
            "fila": [], "escada": [], "protecoes": [], "limiteBolas": 9, "rodada": 0,
        }
        sala = cls(dados, list(questoes), agora)
        sala._premios(dados["porPessoa"] or len(sala.questoes))
        return sala

    @property
    def fase(self) -> str:
        return self.dados["fase"]

    @property
    def indice(self) -> int:
        return self.dados["indice"]

    @property
    def jogadores(self) -> Dict[str, Dict[str, Any]]:
        return self.dados["jogadores"]

    @property
    def nome_do_jogo(self) -> str:
        return JOGOS_NOVOS[self.dados["jogo"] - 11]

    def _jogador(self, ident: Any) -> Dict[str, Any]:
        pessoa = self.jogadores.get(ident) if isinstance(ident, str) else None
        exigir(pessoa, "Participante não encontrado nesta sala.")
        return pessoa

    def _premios(self, n: int) -> None:
        n = max(1, n)
        self.dados["escada"] = [_arredondar(1_000_000 * ((i + 1) / n) ** 2) for i in range(n)]
        self.dados["protecoes"] = sorted({k for k in (n // 3, 2 * n // 3) if k > 0})

    def _equilibrar(self) -> None:
        if self.dados["jogo"] != 13:
            return
        for t in self.dados["times"]:
            t["membros"] = 0
        for i, j in enumerate(self.jogadores.values()):
            time = self.dados["times"][i % 2]
            j["equipe"] = time["nome"]
            time["membros"] += 1

    def entrar(self, nome: Any, aluno_id: Optional[str] = None) -> str:
        if aluno_id:
            for ident, pessoa in self.jogadores.items():
                if pessoa.get("alunoId") == aluno_id:
                    return ident
        exigir(self.fase == "espera", "A partida já começou. Aguarde a próxima sala.")
        exigir(len(self.jogadores) < MAX_JOGADORES, "A sala atingiu o limite de 100 participantes.")
        exigir(isinstance(nome, str), "Informe um nome para participar.")
        apelido = limpar_nome(nome)
        exigir(0 < len(apelido) <= 30, "Use um nome de 1 a 30 caracteres.")
        chave = apelido.lower()
        exigir(all(j["nome"].lower() != chave for j in self.jogadores.values()),
               "Esse nome já está na sala. Escolha outro.")
        ident = novo_id()
        self.jogadores[ident] = {
            "nome": apelido, "alunoId": aluno_id, "pontos": 0, "acertos": 0, "estrelas": 0, "bonus": 0,
            "respostas": [], "equipe": "", "sequencia": 0, "casas": 0, "degrau": 0, "protegido": 0,
            "ajudaEm": -1, "eliminadas": [], "cartela": [None] * 9, "marcados": 0, "ordens": [],
            "movimentos": [], "variacao": 0,
        }
        self._equilibrar()
        return ident

    def remover(self, ident: Any) -> None:
        exigir(self.fase == "espera", "Só é possível remover participantes antes do início.")
        self._jogador(ident)
        del self.jogadores[ident]
        self._equilibrar()

    def _pergunta(self) -> None:
        d = self.dados
        d["indice"] += 1
        d["inicio"] = self.agora()
        d["prazo"] = d["inicio"] + d["segundos"] * 1000
        d["esgotou"] = False
        if d["jogo"] == 11:
            d["limitesBingo"].append(d["segundos"])
        d["respondidas"] = 0
        d["contagens"] = [0] * len(self.questoes[d["indice"]]["alternativas"])
        d["fase"] = "pergunta"

    def _dono(self, i: int) -> Optional[Dict[str, Any]]:
        fila, n = self.dados["fila"], self.dados["porPessoa"] or 1
        if not fila or i < 0:
            return None
        pos = i // n
        return self.jogadores.get(fila[pos]) if 0 <= pos < len(fila) else None

    def avancar(self, por_pessoa: Any = None) -> None:
        d = self.dados
        exigir(self.fase in ("espera", "correcao"), "Avance depois da correção.")
        exigir(self.jogadores, "Aguarde a entrada de pelo menos um participante.")
        if d["jogo"] == 14 and self.fase == "espera":
            n = len(self.jogadores)
            maximo = len(self.questoes) // n
            exigir(maximo >= 1, "Não há uma questão diferente para cada participante. Amplie a seleção no banco ou reduza o grupo.")
            if por_pessoa is None:
                pedido = min(40, maximo)
            else:
                exigir(inteiro(por_pessoa) and 1 <= por_pessoa <= 40, "Escolha de 1 a 40 questões por participante.")
                pedido = int(por_pessoa)
                exigir(pedido <= maximo, f"Reduza para até {maximo} por participante ou amplie a seleção no banco.")
            d["porPessoa"] = pedido
            d["fila"] = list(self.jogadores)
            d["rodada"] = n * pedido
            self.questoes = self.questoes[: d["rodada"]]
            self._premios(pedido)
        if self.indice + 1 == len(self.questoes):
            return self.finalizar()
        if not d["comecou"]:
            d["comecou"] = self.agora()
        self._pergunta()

    def _resposta(self, j: Dict[str, Any], i: int) -> Optional[Dict[str, Any]]:
        respostas = j.get("respostas") or []
        return respostas[i] if 0 <= i < len(respostas) else None

    def _disponivel(self, ident: Any, indice: Any) -> Dict[str, Any]:
        j = self._jogador(ident)
        exigir(self.fase == "pergunta", "Aguarde uma questão aberta.")
        exigir(inteiro(indice) and indice == self.indice, "A questão mudou. Confira a tela e tente novamente.")
        if self.dados["jogo"] == 14:
            exigir(j is self._dono(self.indice), "Aguarde a sua vez de jogar.")
        exigir(not self.dados["esgotou"] and self.agora() < self.dados["prazo"], "O tempo desta questão terminou.")
        exigir(not self._resposta(j, self.indice), "Sua resposta já foi registrada.")
        return j

    def mais_tempo(self) -> None:
        d = self.dados
        exigir(d["jogo"] == 11 and self.fase == "pergunta", "Reabra o tempo somente em uma pergunta do bingo ao vivo.")
        agora = self.agora()
        exigir(d["esgotou"] or agora >= d["prazo"], "O tempo atual ainda está em andamento.")
        d["limitesBingo"][self.indice] += d["segundos"]
        d["inicio"] = agora
        d["prazo"] = agora + d["segundos"] * 1000
        d["esgotou"] = False

    def _chave(self, j: Optional[Dict[str, Any]], i: int) -> str:
        correta = self.questoes[i]["gabarito"]
        ordem = (j or {}).get("ordens") or []
        if i < len(ordem) and ordem[i]:
            return LETRAS[ordem[i].index(LETRAS.index(correta))]
        return correta

    def ajuda(self, ident: Any, indice: Any) -> List[str]:
        exigir(self.dados["jogo"] == 14, "A ajuda pertence ao Rumo ao Milhão.")
        j = self._disponivel(ident, indice)
        exigir(j["ajudaEm"] < 0, "Você já usou a ajuda nesta partida.")
        q = self.questoes[self.indice]
        exigir(len(q["alternativas"]) >= 4, "A ajuda exige quatro ou cinco alternativas.")
        erradas = [l for l in LETRAS[:len(q["alternativas"])] if l != q["gabarito"]]
        j["eliminadas"] = sorted(embaralhar(erradas)[:2])
        j["ajudaEm"] = self.indice
        return list(j["eliminadas"])

    def responder(self, ident: Any, indice: Any, letra: Any, rota: Any = "segura") -> bool:
        j = self._disponivel(ident, indice)
        exigir(isinstance(letra, str) and len(letra) == 1 and letra in LETRAS[:len(self.dados["contagens"])],
               "Selecione uma alternativa válida.")
        exigir(j["ajudaEm"] != self.indice or letra not in j["eliminadas"], "Esta alternativa foi eliminada.")
        if self.dados["jogo"] == 15:
            rota = "segura" if rota is None else rota
            exigir(rota in ("segura", "ousada"), "Escolha uma rota válida.")
        ordem = j["ordens"][self.indice] if self.indice < len(j.get("ordens") or []) else None
        original = LETRAS[ordem[LETRAS.index(letra)]] if ordem else letra
        usados = (self.dados["limitesBingo"][self.indice] - self.dados["segundos"]) * 1000 if self.dados["jogo"] == 11 else 0
        while len(j["respostas"]) <= self.indice:
            j["respostas"].append(None)
        j["respostas"][self.indice] = {
            "letra": letra, "original": original, "tempoMs": usados + max(0, self.agora() - self.dados["inicio"]),
            "rota": rota if self.dados["jogo"] == 15 else "",
        }
        if self.dados["jogo"] == 11:
            j["cartela"][self.indice] = _numero(self.indice, letra)
        self.dados["respondidas"] += 1
        return True

    def _pontuar(self, j: Dict[str, Any], q: Dict[str, Any]) -> None:
        r = self._resposta(j, self.indice)
        ok = bool(r) and r.get("original") == q["gabarito"]
        if ok:
            j["acertos"] += 1
        if r:
            self.dados["contagens"][LETRAS.index(r["original"])] += 1
        antes = j["pontos"]
        jogo = self.dados["jogo"]
        if jogo in (12, 13):
            j["sequencia"] = j["sequencia"] + 1 if ok else 0
            estrelas = min(5, j["sequencia"] - 1) if jogo == 12 and ok else 0
            bonus = estrelas * self.dados["valorEstrela"]
            j["estrelas"] += estrelas
            j["bonus"] += bonus
            if r:
                r["estrelas"] = estrelas
                r["bonus"] = bonus
                r["base"] = 500 + _arredondar(500 * (1 - r["tempoMs"] / (self.dados["segundos"] * 1000))) if ok else 0
                j["pontos"] += r["base"] + bonus
        elif jogo == 14:
            j["degrau"] = j["degrau"] + 1 if ok else j["protegido"]
            if j["degrau"] in self.dados["protecoes"]:
                j["protegido"] = j["degrau"]
            j["pontos"] = self.dados["escada"][j["degrau"] - 1] if j["degrau"] else 0
        elif jogo == 15:
            ousada = bool(r) and r.get("rota") == "ousada"
            j["casas"] = max(0, j["casas"] + ((2 if ousada else 1) if ok else (-1 if ousada else 0)))
            j["pontos"] = j["casas"]
        j["variacao"] = j["pontos"] - antes
        while len(j["movimentos"]) <= self.indice:
            j["movimentos"].append(0)
        j["movimentos"][self.indice] = j["variacao"]
        if r:
            r["ganho"] = j["variacao"]

    def _duelo(self) -> None:
        times = self.dados["times"]
        if len(times) < 2:
            return
        q = self.questoes[self.indice]
        for t in times:
            t["acertos"] = sum(
                1 for j in self.jogadores.values()
                if j.get("equipe") == t["nome"] and (self._resposta(j, self.indice) or {}).get("original") == q["gabarito"]
            )
            t["taxa"] = _arredondar(10000 * t["acertos"] / t["membros"]) / 100 if t["membros"] else 0
        a, b = times
        if not a["membros"] or not b["membros"]:
            return
        diferenca = a["acertos"] * b["membros"] - b["acertos"] * a["membros"]
        if diferenca:
            (a if diferenca > 0 else b)["vitorias"] += 1

    def fechar(self) -> None:
        d = self.dados
        exigir(self.fase == "pergunta", "Não há uma questão aberta para encerrar.")
        if d["jogo"] == 11:
            if self.indice < 8:
                return self._pergunta()
            d["bolas"] = embaralhar([_numero(i, q["gabarito"]) for i, q in enumerate(self.questoes)])
            d.update(fase="sorteio", inicio=0, prazo=0)
            return
        q = self.questoes[self.indice]
        if d["jogo"] == 14:
            dono = self._dono(self.indice)
            if dono:
                self._pontuar(dono, q)
        else:
            for j in self.jogadores.values():
                self._pontuar(j, q)
        if d["jogo"] == 13:
            self._duelo()
        d["fase"] = "correcao"

    def sortear(self, n_sorteios: Any) -> int:
        d = self.dados
        exigir(self.fase == "sorteio", "O sorteio só está disponível após as nove perguntas.")
        exigir(inteiro(n_sorteios) and n_sorteios == len(d["sorteados"]), "Essa bola já foi sorteada. Confira o painel.")
        bola = d["bolas"].pop()
        d["sorteados"].append(bola)
        for j in self.jogadores.values():
            if bola in j["cartela"]:
                j["marcados"] += 1
                j["pontos"] = j["marcados"]
                j["acertos"] = j["marcados"]
        if not d["bolas"]:
            d["fase"] = "final"
        return bola

    def _correcao_bola(self) -> Optional[Dict[str, Any]]:
        sorteados = self.dados["sorteados"]
        if not sorteados:
            return None
        bola = sorteados[-1]
        i, k = divmod(bola - 1, 4)
        q = self.questoes[i]
        imgs = q.get("imagensAlternativas") or []
        return {
            "letra": CASAS[i], "numero": bola, "alternativa": q["alternativas"][k],
            "imagem": imgs[k] if k < len(imgs) else "", "explicacao": q.get("explicacao") or "",
        }

    def abrir_jogo(self) -> None:
        raise RegraErro("Esta modalidade não tem uma jogada separada.")

    def jogar(self, ident: Any, b: Dict[str, Any]) -> bool:
        raise RegraErro("Esta modalidade não tem uma jogada separada.")

    def encerrar_jogo(self) -> None:
        raise RegraErro("Esta modalidade não tem uma jogada separada.")

    def registrar(self, ident: str, indice: int, letra: str, tempo_ms: int) -> None:
        return

    def prazo_ativo(self) -> Optional[int]:
        d = self.dados
        if self.fase == "pergunta" and not d.get("esgotou"):
            return d["prazo"]
        return None

    def expirar(self) -> bool:
        if self.fase != "pergunta" or self.agora() < self.dados["prazo"]:
            return False
        if self.dados["jogo"] == 11:
            if self.dados["esgotou"]:
                return False
            self.dados["esgotou"] = True
            return True
        self.fechar()
        return True

    def finalizar(self) -> None:
        exigir(self.fase == "correcao", "Conclua a rodada antes de encerrar a partida.")
        if self.dados["jogo"] == 14:
            exigir(self.indice + 1 == len(self.questoes), "Aguarde a conclusão de todos os turnos.")
        self.dados.update(fase="final", inicio=0, prazo=0)

    def _balanco(self) -> List[Dict[str, Any]]:
        grupos: Dict[str, Dict[str, Any]] = {}
        campos = ("ano", "disciplina", "habilidade", "referencia", "descritor", "dificuldade")
        for i in range(self.indice + 1):
            q = self.questoes[i]
            chave = json.dumps([q.get(c) for c in campos])
            if chave not in grupos:
                grupos[chave] = {
                    **_presentes(q, "ano", "disciplina", "habilidade", "referencia", "descritor", "foco", "dificuldade"),
                    "itens": 0, "total": 0, "acertos": 0, "erros": 0, "ausentes": 0,
                }
            linha = grupos[chave]
            linha["itens"] += 1
            pessoas = [self._dono(i)] if self.dados["jogo"] == 14 else list(self.jogadores.values())
            for p in pessoas:
                if not p:
                    continue
                linha["total"] += 1
                r = self._resposta(p, i)
                linha["ausentes" if not r else "acertos" if r.get("original") == q["gabarito"] else "erros"] += 1
        return sorted(grupos.values(), key=lambda g: g["acertos"] / g["total"] if g["total"] else 0)

    def _ranking(self) -> List[Dict[str, Any]]:
        sigilo = self.dados["jogo"] == 11 and self.fase != "final"
        ordem = sorted(self.jogadores.values(), key=lambda j: -j["pontos"])
        ranking, posicao = [], 0
        for i, p in enumerate(ordem):
            if not i or ordem[i - 1]["pontos"] != p["pontos"]:
                posicao = i + 1
            linha = {
                "nome": p["nome"], "posicao": posicao, "pontos": p["pontos"],
                "acertos": 0 if sigilo else p["acertos"], "bonus": p["bonus"], "estrelas": p["estrelas"],
                "pontosRespostas": p["pontos"] - p["bonus"], "equipe": p.get("equipe") or "",
                "sequencia": p.get("sequencia") or 0, "casas": p.get("casas") or 0,
                "degrau": p.get("degrau") or 0, "protegido": p.get("protegido") or 0,
            }
            if self.dados["jogo"] == 11:
                linha.update(marcados=p["marcados"], preenchidos=sum(1 for n in p["cartela"] if n))
            ranking.append(linha)
        return ranking

    def _vencedores(self, ranking: List[Dict[str, Any]]) -> List[str]:
        if self.fase != "final":
            return []
        if self.dados["jogo"] == 13 and all(t["membros"] for t in self.dados["times"]):
            maximo = max(t["vitorias"] for t in self.dados["times"])
            return [t["nome"] for t in self.dados["times"] if t["vitorias"] == maximo]
        if self.dados["jogo"] == 11 and (not ranking or ranking[0].get("marcados") != 9):
            return []
        return [p["nome"] for p in ranking if p["posicao"] == 1 and p["pontos"] > 0]

    def _revisao(self, j: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        saida = []
        for i, q in enumerate(self.questoes[: self.indice + 1]):
            gabarito = self._chave(j, i)
            r = self._resposta(j, i) if j else None
            resposta = r.get("letra") if r else None
            ordem = j["ordens"][i] if j and i < len(j.get("ordens") or []) else None
            saida.append({
                "indice": i, "letra": CASAS[i], "questao": _ficha(q, ordem), "gabarito": gabarito,
                "numeroCorreto": _numero(i, gabarito), "explicacao": q.get("explicacao") or "",
                "resposta": resposta, "numero": _numero(i, resposta), "acertou": resposta == gabarito,
            })
        return saida

    def _turno(self, j: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        d, n, i = self.dados, self.dados["porPessoa"] or 1, self.indice
        vez = i // n if i >= 0 else 0
        p = self._dono(i) if i >= 0 else None
        numero = 0 if i < 0 else 1 + i % n
        cor = self.fase == "correcao"
        maximo = min(40, len(self.questoes) // max(1, len(self.jogadores)))
        pessoas = list(self.jogadores.values())
        turno = {
            "porPessoa": n, "maximo": maximo, "ordem": vez + 1, "numero": numero,
            "nome": (p or {}).get("nome") or "", "minha": bool(p) and p is j,
            "proximo": "", "posicao": pessoas.index(j) + 1 if j in pessoas else 0,
        }
        fila = d["fila"]
        if vez + 1 < len(fila):
            prox = self.jogadores.get(fila[vez + 1])
            turno["proximo"] = (prox or {}).get("nome") or ""
        if p and self.fase != "final":
            r = self._resposta(p, i) if cor else None
            turno.update(
                pontos=p["pontos"], degrau=p["degrau"],
                protegido=d["escada"][p["protegido"] - 1] if p["protegido"] else 0,
                ganho=p.get("variacao") if cor else None,
                resposta=r.get("letra") if r else None,
                ajudaUsada=p["ajudaEm"] != -1,
            )
        if self.fase == "final":
            historico = []
            for k, ident in enumerate(fila):
                pessoa = self.jogadores[ident]
                if j and pessoa is not j:
                    continue
                historico.append({
                    "nome": pessoa["nome"], "pontos": pessoa["pontos"],
                    "ganhos": pessoa["movimentos"][k * n:(k + 1) * n],
                })
            turno["historico"] = historico
        return turno

    def estado(self, ident: Optional[str] = None) -> Dict[str, Any]:
        d = self.dados
        j = None if ident is None else self._jogador(ident)
        final, cor, pergunta = self.fase == "final", self.fase == "correcao", self.fase == "pergunta"
        q = self.questoes[self.indice] if (cor or pergunta) and 0 <= self.indice < len(self.questoes) else None
        ranking = self._ranking()
        r = self._resposta(j, self.indice) if j else None
        ordem = j["ordens"][self.indice] if j and self.indice < len(j.get("ordens") or []) else None
        eu = None
        if j:
            movimentos = j.get("movimentos") or []
            eu = {
                **next(linha for linha in ranking if linha["nome"] == j["nome"]),
                "resposta": r.get("letra") if q and r else None,
                "ganho": (movimentos[self.indice] if self.indice < len(movimentos) else 0) if cor else None,
                "bonusRodada": (r or {}).get("bonus", 0) if cor else None,
                "rota": (r or {}).get("rota") or "",
                "ajudaDisponivel": d["jogo"] == 14 and pergunta and self._dono(self.indice) is j and not r
                and j["ajudaEm"] < 0 and q is not None and len(q["alternativas"]) >= 4,
                "eliminadas": list(j["eliminadas"]) if j["ajudaEm"] == self.indice else [],
            }
            if d["jogo"] == 11:
                eu["cartela"] = list(j["cartela"])
        pessoas = (
            [{"nome": p["nome"], "token": i, "equipe": p.get("equipe") or ""} for i, p in self.jogadores.items()]
            if not j and self.fase == "espera" else []
        )
        saida = {
            "codigo": d["codigo"], "titulo": d["titulo"], "fase": self.fase, "indice": self.indice,
            "total": len(self.questoes), "segundos": d["segundos"], "inicio": d["inicio"], "prazo": d["prazo"],
            "agora": self.agora(), "quantidade": len(self.jogadores),
            "respondidas": d["respondidas"] if q else 0,
            "questao": _ficha(q, ordem) if q else None,
            "gabarito": q["gabarito"] if cor and q else None,
            "explicacao": (q.get("explicacao") or "") if cor and q else None,
            "contagens": list(d["contagens"]) if cor else [],
            "ranking": ranking, "eu": eu, "participantes": pessoas, "vencedores": self._vencedores(ranking),
            "valorEstrela": d["valorEstrela"], "jogo": d["jogo"], "nomeJogo": self.nome_do_jogo,
            "duracaoJogo": 0, "habilitados": 0,
        }
        if not j and final:
            saida["balanco"] = self._balanco()
        if d["jogo"] == 11:
            agora = self.agora()
            saida.update(
                sorteio="corretos", misturarOpcoes=False,
                tempoEsgotado=pergunta and (d["esgotou"] or agora >= d["prazo"]),
                correcaoBola=self._correcao_bola(), sorteados=list(d["sorteados"]),
                ultimaBola=d["sorteados"][-1] if d["sorteados"] else None,
                limiteBolas=d["limiteBolas"], semBingo=final and not saida["vencedores"],
                revisao=self._revisao(j) if final else [],
                cartelas=[] if j or self.fase not in ("sorteio", "final") else [
                    {"nome": p["nome"], "cartela": list(p["cartela"]), "marcados": p["marcados"],
                     "preenchidos": sum(1 for n in p["cartela"] if n)}
                    for p in self.jogadores.values()
                ],
            )
        if d["jogo"] == 13:
            saida["equipes"] = [dict(t) for t in d["times"]]
        if d["jogo"] == 14:
            saida.update(turno=self._turno(j), escada=list(d["escada"]), protecoes=list(d["protecoes"]))
        return saida

    def csv(self) -> str:
        d = self.dados
        exigir(self.fase in ("final", "correcao"), "Aguarde o resultado para baixar o relatório.")
        cab = [
            "Sala", "PIN", "Jogo", "Participante", "Equipe", "Posição individual", "Pontos totais", "Acertos totais",
            "Questão", "ID", "Ano", "Componente", "Habilidade", "Descritor", "Referência", "Foco", "Nível de aprendizagem",
            "Enunciado", "Resposta na tela", "Gabarito na tela", "Resposta original", "Gabarito original", "Situação",
            "Tempo de resposta (ms)", "Tempo limite (s)", "Variação da rodada", "Bônus da questão", "Bônus acumulado",
            "Rota", "Ajuda usada", "Número da cartela", "Número correto", "Número sorteado", "Marcas", "Ordem do sorteio",
            "Vitórias da equipe", "Venceu",
        ]
        if d["jogo"] == 14:
            cab.append("Total após a questão")
        linhas = [_linha_csv(cab)]
        ranking = self._ranking()
        vencedores = self._vencedores(ranking)
        por_nome = {j["nome"]: j for j in self.jogadores.values()}
        times = {t["nome"]: t for t in d["times"]}
        for item in ranking:
            j = por_nome[item["nome"]]
            time = times.get(j.get("equipe") or "")
            bingo = d["jogo"] == 11
            chave_vitoria = j.get("equipe") if time and all(t["membros"] for t in d["times"]) else j["nome"]
            venceu = chave_vitoria in vencedores
            acumulado = 0
            for i in range(self.indice + 1):
                if d["jogo"] == 14 and self._dono(i) is not j:
                    continue
                q = self.questoes[i]
                r = self._resposta(j, i)
                correta = self._chave(j, i)
                marcada = bingo and j["cartela"][i] in d["sorteados"]
                movimento = j["movimentos"][i] if i < len(j["movimentos"]) else 0
                campos = [
                    d["titulo"], d["codigo"], self.nome_do_jogo, item["nome"], j.get("equipe") or "", item["posicao"],
                    j["pontos"], j["acertos"],
                    CASAS[i] if bingo else (1 + i % d["porPessoa"] if d["jogo"] == 14 else i + 1),
                    q.get("id"), q.get("ano"), q.get("disciplina"), q.get("habilidade"), q.get("descritor"),
                    q.get("referencia"), q.get("foco"), q.get("dificuldade"), q.get("enunciado"),
                    (r or {}).get("letra"), correta, (r or {}).get("original"), q["gabarito"],
                    "Sem resposta" if not r else "Acerto" if r.get("original") == q["gabarito"] else "Erro",
                    (r or {}).get("tempoMs"), d["limitesBingo"][i] if bingo and i < len(d["limitesBingo"]) else d["segundos"],
                    int(bool(marcada)) if bingo else movimento, (r or {}).get("bonus") or 0, j["bonus"],
                    (r or {}).get("rota") or "",
                    ("Sim" if i == j["ajudaEm"] else "Não") if d["jogo"] == 14 else "",
                    j["cartela"][i] if bingo else "", _numero(i, correta) if bingo else "",
                    ("Sim" if marcada else "Não") if bingo and j["cartela"][i] else "",
                    j["marcados"] if bingo else "", " ".join(str(n) for n in d["sorteados"]) if bingo else "",
                    time["vitorias"] if time else "",
                    ("Sim" if venceu else "Não") if self.fase == "final" else "",
                ]
                if d["jogo"] == 14:
                    acumulado += movimento
                    campos.append(acumulado)
                linhas.append(_linha_csv(campos))
        return "\ufeff" + "\r\n".join(linhas) + "\r\n"


def abrir(dados: Dict[str, Any], questoes: List[Dict[str, Any]], agora: Callable[[], int] = relogio):
    from app.ao_vivo.motor import Sala
    if dados.get("jogo", -1) >= 11:
        return SalaNova(dados, questoes, agora)
    return Sala(dados, questoes, agora)


def nova_sala(codigo: Any, questoes: Any, segundos: Any, titulo: Any = None, jogo: Any = -1,
              duracao_jogo: Any = 25, valor_estrela: Any = 10, agora: Callable[[], int] = relogio,
              por_pessoa: Any = None):
    if inteiro(jogo) and jogo >= 11:
        return SalaNova.nova(codigo, questoes, segundos, titulo, jogo, duracao_jogo, valor_estrela, agora, por_pessoa)
    from app.ao_vivo.motor import Sala
    return Sala.nova(codigo, questoes, segundos, titulo, jogo, duracao_jogo, valor_estrela, agora)
