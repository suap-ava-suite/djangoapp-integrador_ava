"""Testes do reenvio de diários pelo admin (issue #121)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.urls import reverse

from integrador.admin import resumo_reenvio
from integrador.models import Ambiente, Solicitacao
from integrador.reenvio import LIMITE_ADMIN
from integrador.test_reenvia_diarios import diario
from integrador.utils import SyncError

BROKER = "integrador.reenvio.Suap2LocalSuapBroker.sync_up_enrolments"
CHANGELIST = "admin:integrador_solicitacao_changelist"


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies")
class ReenvioAdminTestCase(TestCase):
    def setUp(self):
        self.ambiente = Ambiente.objects.create(
            nome="AVA Acadêmico",
            url="https://ava.example/",
            ordem=1,
            expressao_seletora="campus['sigla'] == 'ZL'",
            local_suap_token="tok",  # noqa: S106
            local_suap_active=True,
            tool_sga_active=False,
        )
        self.user = get_user_model().objects.create_user(username="suporte", password="x", is_staff=True)  # noqa: S106
        for codename in ("view_solicitacao", "pode_reenviar_diario"):
            self.user.user_permissions.add(Permission.objects.get(codename=codename))
        self.client.force_login(self.user)

    def solicitacao(self, recebido: dict, **kwargs) -> Solicitacao:
        return Solicitacao.objects.create(
            ambiente=self.ambiente, recebido=recebido, status=Solicitacao.Status.SUCESSO, **kwargs
        )

    def acao(self, nome: str, ids: list[int]):
        return self.client.post(
            reverse(CHANGELIST), {"action": nome, "_selected_action": [str(i) for i in ids]}, follow=True
        )

    def test_simulacao_mostra_decisao_por_usuario(self):
        original = self.solicitacao(diario(10))
        resposta_moodle = {"simulacao": True, "reenvio": {"aluno1": "nunca_logou", "aluno2": "login_mais_recente"}}
        with patch(BROKER, return_value=resposta_moodle) as broker:
            resposta = self.acao("simular_reenvio", [original.id])
        broker.assert_called_once()
        self.assertContains(resposta, "Simulação: o Moodle só classificou os usuários")
        self.assertContains(resposta, "aluno2")
        self.assertContains(resposta, "login_mais_recente")
        reenvio = Solicitacao.objects.exclude(id=original.id).get()
        self.assertTrue(reenvio.recebido["reenvio"]["simulacao"])
        self.assertEqual(reenvio.recebido["reenvio"]["origem_id"], original.id)

    def test_reenvio_de_um_reenvio_usa_o_original(self):
        original = self.solicitacao(diario(11))
        anterior = self.solicitacao(diario(11) | {"reenvio": {"origem_id": original.id, "simulacao": True}})
        with patch(BROKER, return_value={}):
            resposta = self.acao("reenviar_diario", [anterior.id])
        self.assertContains(resposta, "local_suap dele é anterior à 4.5.121")
        novo = Solicitacao.objects.order_by("-id").first()
        self.assertEqual(novo.recebido["reenvio"]["origem_id"], original.id)
        self.assertFalse(novo.recebido["reenvio"]["simulacao"])

    def test_falha_do_moodle_aparece_na_pagina(self):
        original = self.solicitacao(diario(12))
        with patch(BROKER, side_effect=SyncError("Moodle fora", 503)):
            resposta = self.acao("reenviar_diario", [original.id])
        self.assertContains(resposta, "falha 503")
        self.assertContains(resposta, "Moodle fora")

    def test_nada_elegivel(self):
        sem_json = Solicitacao.objects.create(ambiente=self.ambiente, status=Solicitacao.Status.SUCESSO)
        self.ambiente.local_suap_active = False
        self.ambiente.save()
        inativo = self.solicitacao(diario(13))
        with patch(BROKER) as broker:
            resposta = self.acao("reenviar_diario", [sem_json.id, inativo.id])
        broker.assert_not_called()
        self.assertContains(resposta, "Nenhum diário marcado pode ser reenviado.")

    def test_limite_de_diarios(self):
        ids = [self.solicitacao(diario(100 + i)).id for i in range(LIMITE_ADMIN + 1)]
        with patch(BROKER) as broker:
            resposta = self.acao("reenviar_diario", ids)
        broker.assert_not_called()
        self.assertContains(resposta, f"Marque no máximo {LIMITE_ADMIN} diários por vez.")

    def test_sem_permissao_nao_ve_a_acao(self):
        self.user.user_permissions.remove(Permission.objects.get(codename="pode_reenviar_diario"))
        resposta = self.client.get(reverse(CHANGELIST))
        self.assertNotContains(resposta, "simular_reenvio")

    def test_filtro_de_reenvio(self):
        comum = self.solicitacao(diario(20))
        real = self.solicitacao(diario(21) | {"reenvio": {"origem_id": comum.id, "simulacao": False}})
        simulada = self.solicitacao(diario(22) | {"reenvio": {"origem_id": comum.id, "simulacao": True}})
        esperado = {"nao": comum, "real": real, "simulacao": simulada}
        for valor, solicitacao in esperado.items():
            resposta = self.client.get(reverse(CHANGELIST), {"reenvio": valor})
            ids = [s.id for s in resposta.context["cl"].result_list]
            self.assertEqual(ids, [solicitacao.id], valor)
        resposta = self.client.get(reverse(CHANGELIST))
        self.assertEqual(len(resposta.context["cl"].result_list), 3)

    def test_resumo_ignora_resposta_estranha(self):
        s = self.solicitacao(diario(30))
        s.respondido = {"reenvio": ["lista"]}
        self.assertEqual(resumo_reenvio(s)["usuarios"], [])
        s.respondido = "texto"
        self.assertTrue(resumo_reenvio(s)["moodle_ignorou"])
