"""Testes do comando reenvia_diarios (issue #119)."""

import io
from datetime import timedelta
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from integrador.models import Ambiente, Solicitacao
from integrador.utils import SyncError

BROKER = "integrador.management.commands.reenvia_diarios.Suap2LocalSuapBroker.sync_up_enrolments"
SLEEP = "integrador.management.commands.reenvia_diarios.time.sleep"


def diario(diario_id: int, campus: str = "ZL", nome: str = "Turma") -> dict:
    return {
        "campus": {"id": 1, "sigla": campus, "descricao": campus},
        "curso": {"id": 1, "codigo": "C1", "nome": "Curso"},
        "turma": {"id": diario_id, "codigo": f"T{diario_id}"},
        "componente": {"id": 1, "sigla": "COMP", "descricao": "Componente"},
        "diario": {"id": diario_id, "sigla": "D", "situacao": "Aberto", "tipo": "regular"},
        "alunos": [{"nome": nome}],
    }


class ReenviaDiariosTestCase(TestCase):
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

    def solicitacao(self, recebido: dict, status=Solicitacao.Status.SUCESSO, dias_atras: int = 0, ambiente=None):
        s = Solicitacao.objects.create(ambiente=ambiente or self.ambiente, recebido=recebido, status=status)
        Solicitacao.objects.filter(id=s.id).update(timestamp=timezone.now() - timedelta(days=dias_atras))
        return Solicitacao.objects.get(id=s.id)

    def run_command(self, *args) -> str:
        out = io.StringIO()
        with patch(SLEEP) as self.sleep:
            call_command("reenvia_diarios", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_lista_o_ultimo_diario_de_cada_turma_sem_enviar(self):
        self.solicitacao(diario(1, nome="velho"), dias_atras=10)
        ultimo = self.solicitacao(diario(1, nome="novo"), dias_atras=5)
        self.solicitacao(diario(2), status=Solicitacao.Status.FALHA)
        self.solicitacao(diario(3, campus="CNAT"))
        antes = Solicitacao.objects.count()
        with patch(BROKER) as broker:
            out = self.run_command("--campus", "ZL", "--dry-run")
        broker.assert_not_called()
        self.assertEqual(Solicitacao.objects.count(), antes)
        self.assertIn("1 diário(s) do campus ZL (dry-run).", out)
        self.assertIn(f"seria reenviado: {ultimo.diario_codigo}", out)
        self.assertNotIn("Resumo", out)

    def test_reenvio_cria_solicitacao_com_a_data_do_primeiro_envio(self):
        primeira = self.solicitacao(diario(1), dias_atras=30)
        self.solicitacao(diario(1), dias_atras=2)  # reenvio manual pelo admin: mesmo JSON, data nova
        with patch(BROKER, return_value={"ok": True}) as broker:
            out = self.run_command("--campus", "ZL", "--site-url", "https://integrador.example/")
        broker.assert_called_once()
        reenvio = Solicitacao.objects.latest("id")
        self.assertEqual(reenvio.status, Solicitacao.Status.SUCESSO)
        self.assertEqual(reenvio.status_code, "200")
        self.assertEqual(reenvio.respondido, {"ok": True})
        self.assertEqual(reenvio.campus_sigla, "ZL")
        dados = reenvio.recebido["reenvio"]
        self.assertEqual(dados["sincronizado_em"], primeira.timestamp.isoformat())
        self.assertFalse(dados["simulacao"])
        self.assertIn("Resumo: 1 enviado(s), 0 falha(s).", out)

    def test_reenvios_anteriores_nao_viram_a_fonte(self):
        original = self.solicitacao(diario(1), dias_atras=30)
        self.solicitacao(diario(1) | {"reenvio": {"origem_id": original.id}})
        with patch(BROKER, return_value={}):
            self.run_command("--campus", "ZL", "--simular")
        reenvio = Solicitacao.objects.latest("id")
        self.assertEqual(reenvio.recebido["reenvio"]["origem_id"], original.id)
        self.assertTrue(reenvio.recebido["reenvio"]["simulacao"])

    def test_falha_no_envio_fica_registrada_e_nao_para_os_outros(self):
        self.solicitacao(diario(1))
        self.solicitacao(diario(2))
        with patch(BROKER, side_effect=[SyncError("Moodle fora", 503), Exception("sem código")]):
            out = self.run_command("--campus", "ZL")
        falhas = Solicitacao.objects.filter(status=Solicitacao.Status.FALHA).order_by("id")
        self.assertEqual([f.status_code for f in falhas], ["503", "500"])
        self.assertEqual(falhas[0].respondido, {"error": "Moodle fora"})
        self.assertIn("Resumo: 0 enviado(s), 2 falha(s).", out)

    def test_lote_pausa_limite_ambiente_e_desde(self):
        outro = Ambiente.objects.create(
            nome="Outro", url="https://outro.example", ordem=2, local_suap_token="t"  # noqa: S106
        )
        for i in range(1, 6):
            self.solicitacao(diario(i))
        self.solicitacao(diario(9), ambiente=outro)
        self.solicitacao(diario(8), dias_atras=40)
        desde = (timezone.localdate() - timedelta(days=1)).isoformat()
        with patch(BROKER, return_value={}) as broker:
            args = ["--campus", "ZL", "--ambiente", str(self.ambiente.id), "--desde", desde]
            out = self.run_command(*args, "--lote", "2", "--pausa", "1.5", "--limite", "4")
        self.assertEqual(broker.call_count, 4)
        self.assertEqual(self.sleep.call_count, 1)
        self.sleep.assert_called_with(1.5)
        self.assertIn("4 diário(s) do campus ZL (reenvio).", out)

    def test_ignora_ambiente_sem_local_suap(self):
        self.ambiente.local_suap_active = False
        self.ambiente.save()
        self.solicitacao(diario(1))
        out = self.run_command("--campus", "ZL", "--dry-run")
        self.assertIn("0 diário(s)", out)

    def test_lote_e_limite_invalidos(self):
        for args in (["--lote", "0"], ["--limite", "0"]):
            with self.assertRaises(CommandError):
                self.run_command("--campus", "ZL", *args)
