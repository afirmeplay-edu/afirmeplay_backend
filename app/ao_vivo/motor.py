# -*- coding: utf-8 -*-
"""Regras da partida da sala online: espera → pergunta → correcao → jogo → final.

O estado mutável fica em `Sala.dados`, um dicionário simples que o estado.py guarda no Redis.
"""
from __future__ import annotations

import json
import math
import time
import unicodedata
from typing import Any, Callable, Dict, List, Optional

from app.ao_vivo.rodadas import JOGOS, RegraErro, executar, inteiro, preparar, tela
from app.ao_vivo.seguranca import novo_id

LETRAS = "ABCDE"
MAX_JOGADORES = 100


def relogio() -> int:
    return int(time.time() * 1000)


def exigir(condicao: Any, mensagem: str) -> None:
    if not condicao:
        raise RegraErro(mensagem)


def _invisivel(c: str) -> bool:
    return c.isspace() or c == "\ufeff" or unicodedata.category(c) in ("Cf", "Cc")


def limpar_nome(nome: str) -> str:
    saida, espaco = [], False
    for c in unicodedata.normalize("NFC", nome):
        if _invisivel(c):
            espaco = True
            continue
        if espaco and saida:
            saida.append(" ")
        espaco = False
        saida.append(c)
    return "".join(saida)


def _texto(valor: Any) -> str:
    if valor is None:
        return ""
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor)


def _linha_csv(campos: List[Any]) -> str:
    saida = []
    for valor in campos:
        texto = _texto(valor)
        inicio = 0
        while inicio < len(texto) and _invisivel(texto[inicio]):
            inicio += 1
        # Aspas isolam separadores e quebras de linha. O apóstrofo evita a execução de fórmulas.
        prefixo = "'" if texto[inicio:inicio + 1] and texto[inicio] in "=@+-＝＠＋－" else ""
        saida.append('"' + prefixo + texto.replace('"', '""') + '"')
    return ";".join(saida)


def _presentes(origem: Dict[str, Any], *campos: str) -> Dict[str, Any]:
    return {c: origem[c] for c in campos if c in origem}


def _questao_publica(q: Dict[str, Any]) -> Dict[str, Any]:
    # Lista explícita para não publicar explicações, chaves de importação nem metadados internos.
    publica = _presentes(q, "ano", "disciplina", "habilidade")
    publica.update(
        dificuldade=q.get("dificuldade") or "", descritor=q.get("descritor") or "",
        referencia=q.get("referencia") or "", texto="" if q.get("texto") is None else q["texto"],
    )
    publica.update(_presentes(q, "enunciado"))
    publica.update(
        alternativas=list(q["alternativas"]), imagens=list(q.get("imagens") or []),
        imagensAlternativas=list(q.get("imagensAlternativas") or []),
    )
    return publica


def _arredondar(valor: float) -> int:
    return math.floor(valor + 0.5)


class Sala:
    def __init__(self, dados: Dict[str, Any], questoes: List[Dict[str, Any]], agora: Callable[[], int] = relogio):
        self.dados = dados
        self.questoes = questoes
        self.agora = agora
        self._ranking_cache = None

    @classmethod
    def nova(cls, codigo: Any, questoes: Any, segundos: Any, titulo: Any = None, jogo: Any = -1,
             duracao_jogo: Any = 25, valor_estrela: Any = 10, agora: Callable[[], int] = relogio) -> "Sala":
        exigir(isinstance(codigo, str) and codigo.strip(), "Informe o PIN da sala.")
        exigir(isinstance(questoes, list) and 1 <= len(questoes) <= 40, "Escolha de 1 a 40 questões para a sala.")
        exigir(inteiro(segundos) and 5 <= segundos <= 300,
               "O tempo por questão deve ser um número inteiro de 5 a 300 segundos.")
        for q in questoes:
            opcoes = q.get("alternativas") if isinstance(q, dict) else None
            gabarito = q.get("gabarito") if isinstance(q, dict) else None
            exigir(isinstance(opcoes, list) and 2 <= len(opcoes) <= 5 and isinstance(gabarito, str)
                   and len(gabarito) == 1 and gabarito in LETRAS[:len(opcoes)],
                   "Confira as alternativas e o gabarito das questões.")
        exigir(inteiro(jogo) and -1 <= jogo < len(JOGOS), "Selecione um jogo disponível.")
        exigir(inteiro(duracao_jogo) and 10 <= duracao_jogo <= 120, "Use um tempo de 10 a 120 segundos para a jogada.")
        exigir(inteiro(valor_estrela) and valor_estrela in (5, 10, 15, 20), "Escolha 5, 10, 15 ou 20 pontos por estrela.")
        dados = {
            "codigo": codigo.strip(),
            "titulo": (titulo.strip() if isinstance(titulo, str) else "") or "Desafio AfirmePlay",
            "segundos": int(segundos), "jogo": int(jogo), "duracaoJogo": int(duracao_jogo),
            "valorEstrela": int(valor_estrela), "jogadores": {}, "fase": "espera", "indice": -1,
            "inicio": 0, "prazo": 0, "respondidas": 0, "contagens": [], "fechado": False,
            "destaques": [], "habilitados": 0, "comecou": 0,
        }
        return cls(dados, list(questoes), agora)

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
        jogo = self.dados["jogo"]
        return JOGOS[jogo] if jogo >= 0 else "Quiz clássico"

    def _jogador(self, ident: Any) -> Dict[str, Any]:
        pessoa = self.jogadores.get(ident) if isinstance(ident, str) else None
        exigir(pessoa, "Participante não encontrado nesta sala.")
        return pessoa

    @staticmethod
    def _resposta(jogador: Dict[str, Any], i: int) -> Optional[Dict[str, Any]]:
        respostas = jogador["respostas"]
        return respostas[i] if 0 <= i < len(respostas) else None

    def _etapa_encerrada(self) -> bool:
        return self.fase == "correcao" or (self.fase == "jogo" and self.dados["fechado"])

    def entrar(self, nome: Any, aluno_id: Optional[str] = None) -> str:
        """Quem já entrou volta com o mesmo acesso e os mesmos pontos, mesmo com a partida em andamento."""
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
            "valorEstrela": self.dados["valorEstrela"], "respostas": [],
        }
        self._ranking_cache = None
        return ident

    def remover(self, ident: Any) -> None:
        exigir(self.fase == "espera", "Só é possível remover participantes antes do início.")
        self._jogador(ident)
        del self.jogadores[ident]
        self._ranking_cache = None

    def avancar(self) -> None:
        d = self.dados
        exigir(self.fase == "espera" or self._etapa_encerrada(), "Inicie a partida ou avance após a correção.")
        exigir(self.jogadores, "Aguarde a entrada de pelo menos um participante.")
        if self.indice + 1 == len(self.questoes):
            return self.finalizar()
        for pessoa in self.jogadores.values():
            pessoa["turno"] = None
        agora = self.agora()
        indice = self.indice + 1
        d.update(
            fechado=False, destaques=[], habilitados=0, indice=indice, inicio=agora,
            prazo=agora + d["segundos"] * 1000, respondidas=0,
            contagens=[0] * len(self.questoes[indice]["alternativas"]), fase="pergunta",
            comecou=d["comecou"] or agora,
        )
        self._ranking_cache = None

    def registrar(self, ident: str, indice: int, letra: str, tempo_ms: int) -> None:
        """Anota uma resposta já validada."""
        respostas = self.jogadores[ident]["respostas"]
        respostas.extend([None] * (indice + 1 - len(respostas)))
        respostas[indice] = {"letra": letra, "tempoMs": tempo_ms}
        self.dados["respondidas"] += 1

    def responder(self, ident: Any, indice: Any, letra: Any) -> bool:
        d, agora = self.dados, self.agora()
        jogador = self._jogador(ident)
        exigir(self.fase == "pergunta", "Aguarde uma questão aberta.")
        exigir(inteiro(indice) and indice == self.indice, "A questão mudou. Confira a tela e tente novamente.")
        exigir(agora < d["prazo"], "O tempo desta questão terminou.")
        exigir(not self._resposta(jogador, self.indice), "Sua resposta já foi registrada.")
        exigir(isinstance(letra, str) and len(letra) == 1 and letra in LETRAS[:len(d["contagens"])],
               "Selecione uma alternativa válida.")
        # O horário de recebimento no servidor é a única referência para todos os aparelhos.
        self.registrar(ident, self.indice, letra, max(0, agora - d["inicio"]))
        return True

    def fechar(self) -> None:
        d = self.dados
        exigir(self.fase == "pergunta", "Não há uma questão aberta para corrigir.")
        q = self.questoes[self.indice]
        duracao = d["segundos"] * 1000
        # Só contabilizamos acertos e pontos aqui, para que o placar ao vivo não antecipe a solução.
        for jogador in self.jogadores.values():
            resposta = self._resposta(jogador, self.indice)
            if not resposta:
                continue
            d["contagens"][LETRAS.index(resposta["letra"])] += 1
            acertou = resposta["letra"] == q["gabarito"]
            restante = duracao - resposta["tempoMs"]
            resposta["ganho"] = 500 + _arredondar(500 * restante / duracao) if acertou else 0
            jogador["pontos"] += resposta["ganho"]
            if acertou:
                jogador["acertos"] += 1
                d["habilitados"] += 1
        d["fase"] = "correcao"
        self._ranking_cache = None

    def abrir_jogo(self) -> None:
        d = self.dados
        exigir(self.fase == "correcao" and d["jogo"] >= 0 and d["habilitados"] > 0,
               "Não há jogadas liberadas nesta rodada.")
        agora = self.agora()
        d.update(fase="jogo", inicio=agora, prazo=agora + d["duracaoJogo"] * 1000)
        for ident, pessoa in self.jogadores.items():
            resposta = self._resposta(pessoa, self.indice)
            if resposta and resposta.get("ganho"):
                preparar(d["jogo"], pessoa)
                if pessoa["turno"]["pronto"]:
                    d["destaques"].append(ident)
        d["fechado"] = len(d["destaques"]) == d["habilitados"]
        self._ranking_cache = None

    def jogar(self, ident: Any, b: Dict[str, Any]) -> bool:
        d = self.dados
        exigir(self.fase == "jogo" and not d["fechado"] and self.agora() < d["prazo"], "As jogadas estão encerradas.")
        indice = b.get("indice")
        exigir(inteiro(indice) and indice == self.indice, "A rodada mudou.")
        pessoa = self._jogador(ident)
        exigir(pessoa.get("turno"), "A jogada é liberada para quem acertou.")
        executar(d["jogo"], pessoa, b)
        if pessoa["turno"]["pronto"]:
            d["destaques"].append(ident)
        d["fechado"] = len(d["destaques"]) == d["habilitados"]
        self._ranking_cache = None
        return pessoa["turno"]["pronto"]

    def encerrar_jogo(self) -> None:
        exigir(self.fase == "jogo" and not self.dados["fechado"], "Esta etapa já terminou.")
        self.dados["fechado"] = True

    def prazo_ativo(self) -> Optional[int]:
        d = self.dados
        if self.fase == "pergunta" or (self.fase == "jogo" and not d["fechado"]):
            return d["prazo"]
        return None

    def expirar(self) -> bool:
        prazo = self.prazo_ativo()
        if prazo is None or self.agora() < prazo:
            return False
        if self.fase == "jogo":
            self.encerrar_jogo()
        else:
            self.fechar()
        return True

    def finalizar(self) -> None:
        exigir(self._etapa_encerrada(), "Encerre a partida após a correção de uma questão.")
        self.dados.update(fase="final", inicio=0, prazo=0)
        self._ranking_cache = None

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
            for p in self.jogadores.values():
                linha["total"] += 1
                r = self._resposta(p, i)
                linha["ausentes" if not r else "acertos" if r["letra"] == q["gabarito"] else "erros"] += 1
        return sorted(grupos.values(), key=lambda g: g["acertos"] / g["total"] if g["total"] else 0)

    def _ranking(self) -> List[Dict[str, Any]]:
        if self._ranking_cache is not None:
            return self._ranking_cache
        ordenados = sorted(self.jogadores.values(), key=lambda j: (-j["pontos"], -j["estrelas"]))
        ranking, posicao, anterior = [], 0, None
        for i, j in enumerate(ordenados):
            marca = (j["pontos"], j["estrelas"])
            if marca != anterior:
                posicao, anterior = i + 1, marca
            linha = {"nome": j["nome"], "pontos": j["pontos"], "acertos": j["acertos"], "posicao": posicao}
            if self.dados["jogo"] >= 0:
                linha.update(estrelas=j["estrelas"], bonus=j["bonus"], pontosRespostas=j["pontos"] - j["bonus"])
                if self.fase == "jogo":
                    linha["passos"] = (j.get("turno") or {}).get("estrelas") or 0
            ranking.append(linha)
        self._ranking_cache = ranking
        return ranking

    def estado(self, ident: Optional[str] = None) -> Dict[str, Any]:
        d = self.dados
        jogador = None if ident is None else self._jogador(ident)
        em_jogo, corrigindo = self.fase == "jogo", self.fase == "correcao"
        atual = self.questoes[self.indice] if corrigindo or self.fase == "pergunta" else None
        ranking = self._ranking()
        eu = None
        if jogador:
            resposta = self._resposta(jogador, self.indice) or {}
            eu = {
                **next(linha for linha in ranking if linha["nome"] == jogador["nome"]),
                "resposta": resposta.get("letra") if atual else None,
                "bonusRodada": resposta.get("bonus", 0) if em_jogo else None,
                "ganho": resposta.get("ganho", 0) if corrigindo or em_jogo else None,
            }
        participantes = (
            [{"nome": p["nome"], "token": i} for i, p in self.jogadores.items()]
            if not jogador and self.fase == "espera" else []
        )
        explicacao = None
        if corrigindo:
            explicacao = "" if atual.get("explicacao") is None else atual["explicacao"]
        saida = {
            "codigo": d["codigo"], "titulo": d["titulo"], "fase": self.fase, "indice": self.indice,
            "total": len(self.questoes), "segundos": d["segundos"], "inicio": d["inicio"], "prazo": d["prazo"],
            "agora": self.agora(), "quantidade": len(self.jogadores),
            "respondidas": d["respondidas"] if atual else 0,
            "questao": _questao_publica(atual) if atual else None,
            "gabarito": atual["gabarito"] if corrigindo else None,
            "explicacao": explicacao,
            "contagens": list(d["contagens"]) if corrigindo else [],
            "ranking": ranking, "eu": eu, "participantes": participantes,
        }
        if not jogador and self.fase == "final":
            saida["balanco"] = self._balanco()
        saida.update(valorEstrela=d["valorEstrela"], jogo=d["jogo"], nomeJogo=self.nome_do_jogo,
                     duracaoJogo=d["duracaoJogo"], habilitados=d["habilitados"])
        if em_jogo:
            saida.update(
                fechado=d["fechado"], concluidos=len(d["destaques"]), minhaVez=tela(d["jogo"], jogador),
                destaques=[] if jogador else [
                    {"nome": self.jogadores[i]["nome"], "t": tela(d["jogo"], self.jogadores[i])} for i in d["destaques"]
                ],
            )
        return saida

    def csv(self) -> str:
        d = self.dados
        exigir(self.fase == "final" or self._etapa_encerrada(), "Aguarde a correção para baixar o relatório.")
        linhas = [_linha_csv([
            "Sala", "PIN", "Participante", "Posição", "Pontos totais", "Acertos totais",
            "Questão", "ID", "Ano", "Componente", "Habilidade", "Enunciado",
            "Resposta", "Gabarito", "Situação", "Tempo de resposta (ms)", "Tempo limite (s)", "Pontos da questão",
            "Descritor", "Referência", "Foco", "Jogo", "Resultado da jogada", "Estrelas da jogada", "Estrelas totais",
            "Nível de aprendizagem", "Valor por estrela", "Bônus da jogada", "Total da rodada", "Bônus acumulado",
            "Pontos de respostas",
        ])]
        por_nome = {j["nome"]: j for j in self.jogadores.values()}
        for linha in self._ranking():
            jogador = por_nome[linha["nome"]]
            for i in range(self.indice + 1):
                q = self.questoes[i]
                r = self._resposta(jogador, i)
                resp = r or {}
                ganho, bonus = resp.get("ganho", 0), resp.get("bonus", 0)
                linhas.append(_linha_csv([
                    d["titulo"], d["codigo"], linha["nome"], linha["posicao"], linha["pontos"], linha["acertos"],
                    i + 1, q.get("id"), q.get("ano"), q.get("disciplina"), q.get("habilidade"), q.get("enunciado"),
                    resp.get("letra"), q["gabarito"],
                    "Sem resposta" if not r else "Acerto" if r["letra"] == q["gabarito"] else "Erro",
                    resp.get("tempoMs"), d["segundos"], ganho, q.get("descritor"), q.get("referencia"), q.get("foco"),
                    self.nome_do_jogo, resp.get("jogada"), resp.get("estrelas", 0), jogador["estrelas"],
                    q.get("dificuldade"), d["valorEstrela"] if d["jogo"] >= 0 else 0, bonus, ganho + bonus,
                    jogador["bonus"], linha["pontos"] - jogador["bonus"],
                ]))
        return "\ufeff" + "\r\n".join(linhas) + "\r\n"


def nomes_de_exibicao(alunos: List[Dict[str, Any]]) -> Dict[str, str]:
    """O placar identifica cada pessoa pelo nome, com até 30 letras. Homônimos recebem o fim da matrícula."""
    def curto(nome: str, fim: str = "") -> str:
        maximo = 30 - len(fim)
        return (nome[:maximo - 1].strip() + "…" if len(nome) > maximo else nome) + fim

    limpos = [(str(a["student_id"]), _texto(a.get("matricula")), limpar_nome(_texto(a.get("nome"))) or "Aluno")
              for a in alunos]
    total: Dict[str, int] = {}
    for _, _, nome in limpos:
        k = curto(nome).lower()
        total[k] = total.get(k, 0) + 1
    usados, nomes = set(), {}
    for ident, matricula, original in limpos:
        nome = curto(original)
        if total[nome.lower()] > 1:
            fim = matricula[-3:]
            nome = curto(original, " · " + (fim or "1"))
            n = 2
            while nome.lower() in usados:
                nome = curto(original, " · " + (fim + "-" if fim else "") + str(n))
                n += 1
        usados.add(nome.lower())
        nomes[ident] = nome
    return nomes
