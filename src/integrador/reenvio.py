"""Reenvio de diários já recebidos ao Moodle (local_suap), usado pelo comando reenvia_diarios e pelo admin.

O local_suap compara ``reenvio.sincronizado_em`` (quando o SUAP enviou o diário) com o último login de cada usuário
e só altera o perfil se a sincronização for mais recente (suap-ava-suite/moodle-local_suap#63).
"""

import logging
import threading
import time
from datetime import date, datetime
from datetime import time as dtime

from django.db import close_old_connections
from django.db.models import Max, Min, Q
from django.utils import timezone

from integrador.brokers.suap2local_suap import Suap2LocalSuapBroker
from integrador.models import Solicitacao

logger = logging.getLogger(__name__)

# Máximo de diários por ação no admin: cada reenvio é uma chamada síncrona ao Moodle.
LIMITE_ADMIN = 20
# Reenvio de um campus inteiro em segundo plano: lotes como no comando reenvia_diarios.
LOTE = 20
PAUSA_ENTRE_LOTES = 5.0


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


def original_de(solicitacao: Solicitacao) -> Solicitacao:
    """A solicitação original recebida do SUAP: um reenvio aponta para ela em ``reenvio.origem_id``."""
    origem_id = (solicitacao.recebido or {}).get("reenvio", {}).get("origem_id")
    if origem_id:
        return Solicitacao.objects.select_related("ambiente").get(id=origem_id)
    return solicitacao


def reenvia_diario(original: Solicitacao, quando: datetime, simulacao: bool, site_url: str) -> Solicitacao:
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


def reenvia_lote(ids: list[int], simulacao: bool, site_url: str, pausa: float = PAUSA_ENTRE_LOTES) -> None:
    """Reenvia as solicitações originais ``ids`` em lotes de ``LOTE``, com pausa entre os lotes."""
    try:
        originais = Solicitacao.objects.filter(id__in=ids).select_related("ambiente").order_by("id")
        for posicao, original in enumerate(originais):
            if posicao and posicao % LOTE == 0:
                time.sleep(pausa)
            reenvia_diario(original, sincronizado_em(original), simulacao, site_url)
    except Exception:
        logger.exception("Falha no reenvio em segundo plano de %d diário(s)", len(ids))
    finally:
        close_old_connections()


def reenvia_lote_em_segundo_plano(ids: list[int], simulacao: bool, site_url: str) -> threading.Thread:
    """Dispara ``reenvia_lote`` numa thread: a página responde logo e o resultado aparece nas solicitações.

    Se o processo reiniciar no meio, os diários que faltam não são enviados; basta repetir (cada envio é idempotente).
    """
    thread = threading.Thread(
        target=reenvia_lote,
        args=(ids, simulacao, site_url),
        daemon=True,
        name="reenvio-lote",
    )
    thread.start()
    return thread
