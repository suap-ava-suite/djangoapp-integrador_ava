"""Reenvia ao Moodle, em lotes, os diários já recebidos do SUAP (issue #119, chamado SUAP 560949).

Atualiza o perfil de quem não faz novo login: o local_suap compara ``reenvio.sincronizado_em`` (quando o
SUAP enviou o diário) com o último login de cada usuário e só altera o perfil se a sincronização for mais
recente.
"""

import time
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from integrador.models import Solicitacao
from integrador.reenvio import reenvia_diario, sincronizado_em, ultimos_diarios


class Command(BaseCommand):
    help = (
        "Reenvia ao Moodle (local_suap), em lotes, o último diário recebido de cada turma de um campus, "
        "para atualizar o perfil de quem não faz novo login."
    )

    def add_arguments(self, parser):
        parser.add_argument("--campus", required=True, help="Sigla do campus (ex.: ZL).")
        parser.add_argument("--ambiente", type=int, help="Só os diários deste ambiente (id).")
        parser.add_argument("--desde", type=date.fromisoformat, help="Só diários recebidos a partir de AAAA-MM-DD.")
        parser.add_argument("--limite", type=int, help="Reenvia no máximo N diários.")
        parser.add_argument("--lote", type=int, default=20, help="Diários por lote (padrão: 20).")
        parser.add_argument("--pausa", type=float, default=5.0, help="Segundos entre lotes (padrão: 5).")
        parser.add_argument("--site-url", default="", help="URL do integrador, para o link da solicitação.")
        modo = parser.add_mutually_exclusive_group()
        modo.add_argument("--dry-run", action="store_true", help="Só lista o que seria reenviado; não envia nada.")
        modo.add_argument(
            "--simular",
            action="store_true",
            help="Envia como simulação: o Moodle classifica os usuários sem gravar nada.",
        )

    def handle(self, *args, **options):
        if options["lote"] < 1 or (options["limite"] is not None and options["limite"] < 1):
            raise CommandError("--lote e --limite devem ser maiores que zero.")
        diarios = ultimos_diarios(options["campus"], options["ambiente"], options["desde"])
        diarios = [d for d in diarios if d.ambiente.can_send_to_local_suap][: options["limite"]]
        modo = "dry-run" if options["dry_run"] else "simulação" if options["simular"] else "reenvio"
        self.stdout.write(f"{len(diarios)} diário(s) do campus {options['campus']} ({modo}).")

        enviados = falhas = 0
        for posicao, original in enumerate(diarios):
            if posicao and posicao % options["lote"] == 0:
                time.sleep(options["pausa"])
            quando = sincronizado_em(original)
            linha = f"{original.diario_codigo} [{original.ambiente}] sincronizado em {quando.isoformat()}"
            if options["dry_run"]:
                self.stdout.write(f"  seria reenviado: {linha}")
                continue
            reenvio = reenvia_diario(original, quando, options["simular"], options["site_url"])
            if reenvio.status == Solicitacao.Status.SUCESSO:
                enviados += 1
                self.stdout.write(f"  ok: {linha} -> solicitação {reenvio.id}")
            else:
                falhas += 1
                self.stdout.write(f"  falha ({reenvio.status_code}): {linha} -> solicitação {reenvio.id}")

        if not options["dry_run"]:
            self.stdout.write(f"Resumo: {enviados} enviado(s), {falhas} falha(s).")
