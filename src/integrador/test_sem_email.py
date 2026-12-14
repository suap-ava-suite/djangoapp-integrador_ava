"""Testes do filtro e da listagem de alunos sem e-mail (chamado SUAP 560946)."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.urls import reverse

from integrador.models import Ambiente, Solicitacao
from integrador.sem_email import alunos_sem_email, ids_com_alunos_sem_email, sem_email

CHANGELIST = "admin:integrador_solicitacao_changelist"


def recebido(diario_id: int, alunos, campus: str = "ZL") -> dict:
    return {
        "campus": {"id": 1, "sigla": campus, "descricao": campus},
        "curso": {"id": 1, "codigo": "C1", "nome": "Curso"},
        "turma": {"id": diario_id, "codigo": f"T{diario_id}"},
        "componente": {"id": 1, "sigla": "COMP", "descricao": "Componente"},
        "diario": {"id": diario_id, "sigla": "D", "situacao": "Aberto"},
        "alunos": alunos,
    }


COM_EMAIL = {"matricula": "1", "nome": "Ana", "email": "ana@x.br"}
SO_ACADEMICO = {
    "matricula": "2",
    "nome": "Bia",
    "email": " ",
    "email_academico": "bia@ifrn.edu.br",
}
SEM_EMAIL = {"matricula": "3", "nome": "Carl", "email": "", "email_preferencial": None}


class SemEmailTestCase(TestCase):
    def test_sem_email(self):
        self.assertFalse(sem_email(COM_EMAIL))
        self.assertFalse(sem_email(SO_ACADEMICO))
        self.assertTrue(sem_email(SEM_EMAIL))
        self.assertTrue(sem_email({"matricula": "4"}))

    def test_alunos_sem_email_ignora_formatos_estranhos(self):
        self.assertEqual(alunos_sem_email(recebido(1, [COM_EMAIL, SEM_EMAIL, "x"])), [SEM_EMAIL])
        self.assertEqual(alunos_sem_email({"alunos": "x"}), [])
        self.assertEqual(alunos_sem_email(None), [])


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies")
class AlunosSemEmailAdminTestCase(TestCase):
    def setUp(self):
        self.ambiente = Ambiente.objects.create(
            nome="AVA",
            url="https://ava.example/",
            ordem=1,
            expressao_seletora="True",
            local_suap_active=False,
        )
        self.com = self.criar(recebido(1, [COM_EMAIL, SO_ACADEMICO]))
        self.sem = self.criar(recebido(2, [COM_EMAIL, SEM_EMAIL]))
        self.outro = self.criar(recebido(3, [SEM_EMAIL], campus="CN"))
        self.criar({"alunos": "nao-e-lista"})
        self.criar({"alunos": ["texto"]})
        user = get_user_model().objects.create_user(username="suporte", password="x", is_staff=True)  # noqa: S106
        user.user_permissions.add(Permission.objects.get(codename="view_solicitacao"))
        self.client.force_login(user)

    def criar(self, dados) -> Solicitacao:
        return Solicitacao.objects.create(
            ambiente=self.ambiente,
            operacao=Solicitacao.Operacao.SYNC_UP_DIARIO,
            recebido=dados,
        )

    def test_subconsulta(self):
        ids = set(Solicitacao.objects.filter(id__in=ids_com_alunos_sem_email()).values_list("id", flat=True))
        self.assertEqual(ids, {self.sem.id, self.outro.id})

    def test_filtro(self):
        resposta = self.client.get(reverse(CHANGELIST), {"sem_email": "sim"})
        self.assertEqual(
            {s.id for s in resposta.context["cl"].result_list},
            {self.sem.id, self.outro.id},
        )
        self.assertContains(self.client.get(reverse(CHANGELIST)), "Com aluno sem e-mail")

    def test_listagem_agrupa_por_matricula(self):
        ids = [s.id for s in Solicitacao.objects.all()]
        resposta = self.client.post(
            reverse(CHANGELIST),
            {
                "action": "listar_alunos_sem_email",
                "_selected_action": [str(i) for i in ids],
            },
        )
        self.assertContains(resposta, "1 aluno")
        alunos = resposta.context["alunos"]
        self.assertEqual(
            [(a["matricula"], a["nome"], a["campus"]) for a in alunos],
            [("3", "Carl", "CN, ZL")],
        )
        self.assertEqual(len(alunos[0]["diarios"]), 2)

    def test_listagem_sem_matricula(self):
        sem_matricula = self.criar(recebido(4, [{"nome": "Dora"}]))
        resposta = self.client.post(
            reverse(CHANGELIST),
            {
                "action": "listar_alunos_sem_email",
                "_selected_action": [str(sem_matricula.id), str(self.com.id)],
            },
        )
        self.assertEqual([a["matricula"] for a in resposta.context["alunos"]], ["?"])
