# -*- coding: utf-8 -*-
"""DDL idempotente do AfirmePlay Ao Vivo no schema do município (city_xxx).

Turma, aluno, questão e usuário ficam sem chave estrangeira de propósito: o resultado
é um retrato do dia da partida. Ele pode chegar dias depois, quando o aluno já mudou de
turma ou a questão foi excluída, e não pode impedir essas exclusões.
"""


def get_ao_vivo_tables_ddl(schema: str) -> str:
    if not schema or not schema.startswith("city_") or not schema.replace("_", "").isalnum():
        raise ValueError(f"Nome de schema inválido: {schema}")
    return f"""
CREATE TABLE IF NOT EXISTS "{schema}".ao_vivo_pacote (
    id VARCHAR(36) PRIMARY KEY,
    class_id VARCHAR(36) NOT NULL,
    school_id VARCHAR(36),
    created_by VARCHAR NOT NULL,
    token_hash VARCHAR(64) NOT NULL,
    alunos JSON NOT NULL,
    gabarito JSON NOT NULL,
    criado_em TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    valido_ate TIMESTAMP NOT NULL
);
COMMENT ON TABLE "{schema}".ao_vivo_pacote IS 'Ao Vivo: pacotes baixados para jogar sem internet, com a lista de alunos e o gabarito usados na conferência';
CREATE INDEX IF NOT EXISTS ix_ao_vivo_pacote_class ON "{schema}".ao_vivo_pacote(class_id);

CREATE TABLE IF NOT EXISTS "{schema}".ao_vivo_partida (
    id VARCHAR(36) PRIMARY KEY,
    pacote_id VARCHAR(36) NOT NULL REFERENCES "{schema}".ao_vivo_pacote(id) ON DELETE CASCADE,
    titulo VARCHAR(120),
    jogo VARCHAR(80),
    segundos INTEGER NOT NULL,
    valor_estrela INTEGER NOT NULL,
    questoes_previstas INTEGER NOT NULL,
    questoes_corrigidas INTEGER NOT NULL,
    situacao VARCHAR(20) NOT NULL,
    criada_em TIMESTAMP NOT NULL,
    atualizado_em TIMESTAMP NOT NULL,
    recebido_em TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_ao_vivo_partida_situacao CHECK (situacao IN ('em_andamento', 'interrompida', 'finalizada'))
);
COMMENT ON TABLE "{schema}".ao_vivo_partida IS 'Ao Vivo: partidas recebidas (separadas das avaliações oficiais)';
CREATE INDEX IF NOT EXISTS ix_ao_vivo_partida_pacote ON "{schema}".ao_vivo_partida(pacote_id);

CREATE TABLE IF NOT EXISTS "{schema}".ao_vivo_participante (
    id VARCHAR(36) PRIMARY KEY,
    partida_id VARCHAR(36) NOT NULL REFERENCES "{schema}".ao_vivo_partida(id) ON DELETE CASCADE,
    student_id VARCHAR(36) NOT NULL,
    nome VARCHAR(120) NOT NULL,
    posicao INTEGER NOT NULL,
    pontos INTEGER NOT NULL,
    acertos INTEGER NOT NULL,
    bonus INTEGER NOT NULL,
    estrelas INTEGER NOT NULL,
    CONSTRAINT uq_ao_vivo_participante UNIQUE (partida_id, student_id)
);
CREATE INDEX IF NOT EXISTS ix_ao_vivo_participante_student ON "{schema}".ao_vivo_participante(student_id);

CREATE TABLE IF NOT EXISTS "{schema}".ao_vivo_resposta (
    id VARCHAR(36) PRIMARY KEY,
    participante_id VARCHAR(36) NOT NULL REFERENCES "{schema}".ao_vivo_participante(id) ON DELETE CASCADE,
    question_id VARCHAR NOT NULL,
    ordem INTEGER NOT NULL,
    resposta VARCHAR(1),
    correta BOOLEAN NOT NULL,
    tempo_ms INTEGER,
    pontos INTEGER NOT NULL,
    bonus INTEGER NOT NULL,
    CONSTRAINT uq_ao_vivo_resposta UNIQUE (participante_id, question_id)
);
CREATE INDEX IF NOT EXISTS ix_ao_vivo_resposta_question ON "{schema}".ao_vivo_resposta(question_id);
"""
