"""Alunos que chegam do SUAP sem nenhum e-mail (chamado SUAP 560946).

O local_suap usa o primeiro e-mail preenchido destas chaves e, se não houver nenhum, cria o usuário com
``<matrícula>@sem-email.invalid`` (suap-ava-suite/moodle-local_suap#57).
"""

from django.db.models.expressions import RawSQL

from integrador.models import Solicitacao

CHAVES_EMAIL = (
    "email_preferencial",
    "email",
    "email_secundario",
    "email_google_classroom",
    "email_academico",
)


def sem_email(aluno: dict) -> bool:
    """True se nenhuma das chaves de e-mail do aluno estiver preenchida."""
    return not any(isinstance(aluno.get(chave), str) and aluno[chave].strip() for chave in CHAVES_EMAIL)


def alunos_sem_email(recebido) -> list[dict]:
    """Os alunos sem e-mail do JSON recebido do SUAP."""
    alunos = recebido.get("alunos") if isinstance(recebido, dict) else None
    if not isinstance(alunos, list):
        return []
    return [aluno for aluno in alunos if isinstance(aluno, dict) and sem_email(aluno)]


def ids_com_alunos_sem_email() -> RawSQL:
    """Subconsulta (PostgreSQL) com o id das solicitações que têm ao menos um aluno sem e-mail."""
    vazio = " || ".join(f"btrim(coalesce(a->>'{chave}', ''))" for chave in CHAVES_EMAIL)
    tabela = Solicitacao._meta.db_table
    return RawSQL(  # noqa: S611 - SQL fixo do código, sem entrada do usuário
        f"SELECT s.id FROM {tabela} s, "  # noqa: S608
        "jsonb_array_elements(CASE WHEN jsonb_typeof(s.recebido->'alunos') = 'array' "
        "THEN s.recebido->'alunos' ELSE '[]'::jsonb END) a "
        f"WHERE jsonb_typeof(a) = 'object' AND {vazio} = ''",
        [],
    )
