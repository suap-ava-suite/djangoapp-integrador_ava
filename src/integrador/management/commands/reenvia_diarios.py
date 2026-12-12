"""Reenvia ao Moodle, em lotes, os diários já recebidos do SUAP (issue #119, chamado SUAP 560949).

Atualiza o perfil de quem não faz novo login: o local_suap compara ``reenvio.sincronizado_em`` (quando o
SUAP enviou o diário) com o último login de cada usuário e só altera o perfil se a sincronização for mais
recente.
"""

import time
from datetime import date, datetime
from datetime import time as dtime

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Max, Min, Q
from django.utils import timezone

from integrador.brokers.suap2local_suap import Suap2LocalSuapBroker
from integrador.models import Solicitacao


def ultimos_diarios(campus: str, ambiente: int | None, desde: date | None):
    """A última solicitação de sync de cada diário (ambiente + diário), com sucesso e com o JSON recebido.

    Ignora as solicitações criadas por este comando: elas repetem um diário antigo com data nova.
    """
    filtro = Q(
        operacao=Solicitacao.Operacao.SYNC_UP_DIARIO,
        status=Solicitacao.Status.SUCESSO,
        campus_sigla=campus,
        recebido__isnull=False,
        ambiente__isnull=False,
    ) & ~Q(recebido__has_key="reenvio")
    if ambiente is not None:
        filtro &= Q(ambiente_id=ambiente)
    if desde is not None:
        filtro &= Q(timestamp__gte=timezone.make_aware(datetime.combine(desde, dtime.min)))
    ultimos = Solicitacao.objects.filter(filtro).values("ambiente_id", "diario_id").annotate(ultimo=Max("id"))
    ids = [linha["ultimo"] for linha in ultimos]
    return Solicitacao.objects.filter(id__in=ids).select_related("ambiente").order_by("id")


def sincronizado_em(original: Solicitacao) -> datetime:
    """Quando o SUAP enviou estes dados pela primeira vez.

    Um reenvio manual pelo admin repete o mesmo JSON com data nova; a data que vale é a do primeiro envio.
    """
    primeira = Solicitacao.objects.filter(
        ambiente_id=original.ambiente_id,
        diario_id=original.diario_id,
        recebido=original.recebido,
    ).aggregate(primeira=Min("timestamp"))["primeira"]
    return primeira or original.timestamp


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
            reenvio = self.reenvia(original, quando, options["simular"], options["site_url"])
            if reenvio.status == Solicitacao.Status.SUCESSO:
                enviados += 1
                self.stdout.write(f"  ok: {linha} -> solicitação {reenvio.id}")
            else:
                falhas += 1
                self.stdout.write(f"  falha ({reenvio.status_code}): {linha} -> solicitação {reenvio.id}")

        if not options["dry_run"]:
            self.stdout.write(f"Resumo: {enviados} enviado(s), {falhas} falha(s).")

    def reenvia(self, original: Solicitacao, quando: datetime, simulacao: bool, site_url: str) -> Solicitacao:
        """Cria a solicitação do reenvio (como o botão "sincronizar" do admin) e a envia ao Moodle."""
        solicitacao = Solicitacao.objects.create(
            ambiente=original.ambiente,
            operacao=original.operacao,
            recebido=original.recebido
            | {
                "reenvio": {
                    "origem_id": original.id,
                    "sincronizado_em": quando.isoformat(),
                    "simulacao": simulacao,
                }
            },
        )
        solicitacao.site_url = site_url.rstrip("/")
        try:
            solicitacao.respondido = Suap2LocalSuapBroker(solicitacao).sync_up_enrolments()
            solicitacao.status = Solicitacao.Status.SUCESSO
            solicitacao.status_code = "200"
        except Exception as erro:
            solicitacao.respondido = {"error": str(getattr(erro, "message", erro))}
            solicitacao.status = Solicitacao.Status.FALHA
            solicitacao.status_code = str(getattr(erro, "code", "500"))
        solicitacao.save()
        return solicitacao
