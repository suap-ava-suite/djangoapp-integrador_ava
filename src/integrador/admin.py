import logging
from datetime import date
from functools import update_wrapper

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.admin import SimpleListFilter, action, display, register
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import JSONField
from django.forms import ModelForm
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.timezone import localtime
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from django_json_widget.widgets import JSONEditorWidget
from dsgovbr.admin import ObjectToolSpec
from import_export.resources import ModelResource

from base.admin import BaseModelAdmin
from integrador.brokers.suap2local_suap import Suap2LocalSuapBroker
from integrador.models import Ambiente, Solicitacao
from integrador.reenvio import (
    LIMITE_ADMIN,
    original_de,
    reenvia_diario,
    reenvia_lote_em_segundo_plano,
    sincronizado_em,
    ultimos_diarios,
)
from integrador.sem_email import alunos_sem_email, ids_com_alunos_sem_email

logger = logging.getLogger(__name__)


####
# Admins
####
@register(Ambiente)
class AmbienteAdmin(BaseModelAdmin):
    class AmbienteResource(ModelResource):
        class Meta:
            model = Ambiente
            export_order = (
                "nome",
                "url",
                "local_suap_token",
                "local_suap_active",
                "tool_sga_token",
                "tool_sga_active",
                "expressao_seletora",
                "ordem",
            )
            import_id_fields = ("nome",)
            fields = export_order
            skip_unchanged = True

    list_display = [
        "nome",
        "checked_url",
        "checked_expressao_seletora",
        "checked_local_suap",
        "checked_tool_sga",
    ]
    history_list_display = list_display
    field_to_highlight = list_display[0]
    search_fields = ["nome", "url"]
    list_filter = []
    fieldsets = [
        (
            _("Identificação"),
            {"fields": ["nome", "url", "expressao_seletora", "ordem"]},
        ),
        (_("Local SUAP"), {"fields": ["local_suap_active", "local_suap_token"]}),
        (_("Tool SGA"), {"fields": ["tool_sga_active", "tool_sga_token"]}),
    ]
    resource_classes = [AmbienteResource]

    def get_queryset(self, request):
        """Otimiza queryset para evitar N+1 queries."""
        return super().get_queryset(request).all()

    @display(description=_("URL"))
    def checked_url(self, obj):
        validation_error = format_html(
            '<span title="{}"> {}</span>',
            _("Erro ao tentar validar a URL deste AVA."),
            "🚫",
        )
        validation_success = format_html(
            '<span title="{}"> {}</span>',
            _("A URL deste AVA foi validada com sucesso."),
            "✅",
        )
        try:
            response = requests.get(f"{obj.url}/version.php", timeout=1)
            message = validation_success if response.status_code == 200 else validation_error
        except Exception:
            message = validation_error
        return format_html('{}<a href="{}">{}🔗</a>', message, obj.url, obj.url)

    @display(description=_("Expressão Seletora"))
    def checked_expressao_seletora(self, obj):
        if obj.expressao_seletora is None or obj.expressao_seletora.strip() == "":
            title = _("Não configurada")
            status = "⚠️"
            color = "orange"
        elif obj.valid_expressao_seletora:
            title = _("Regra validada com sucesso.")
            status = "✅"
            color = "green"
        else:
            title = _("Regra inválida.")
            status = "🚫"
            color = "red"

        es = obj.expressao_seletora or ""
        return format_html(
            '<span title="{title}"> {status}</span><span style="color: {color};">{expressao_seletora}</span>',
            expressao_seletora=(es if es.strip() != "" else ""),
            title=title,
            status=status,
            color=color,
        )

    def _integration_badge(self, obj, active, token_field, api_path, label):
        token = getattr(obj, token_field)
        has_token = bool(token and str(token).strip())

        if not active and not has_token:
            return format_html(
                '<span title="{}">🚫</span>',
                f"{label}: " + str(_("inativo e sem token.")),
            )

        if not active:
            return format_html(
                '<span title="{}">⏸️</span>',
                f"{label}: " + str(_("token configurado, mas inativo.")),
            )

        if not has_token:
            return format_html(
                '<span title="{}">⚠️</span>',
                f"{label}: " + str(_("ativo, mas sem token configurado.")),
            )
        try:
            response = requests.get(
                f"{obj.base_url}{api_path}",
                headers={"Authentication": f"Token {token}"},
                timeout=3,
            )
            if response.status_code == 200:
                data = response.json()
                title = (
                    f"{label}: OK — plugin {data.get('plugin_release', '?')} / Moodle {data.get('moodle_release', '?')}"
                )
                return format_html('<span title="{}">✅</span>', title)
            elif response.status_code == 401:
                return format_html(
                    '<span title="{}">🔑</span>',
                    f"{label}: " + str(_("token inválido (401).")),
                )
            else:
                return format_html(
                    '<span title="{}">❌</span>',
                    f"{label}: " + str(_("resposta inesperada")) + f" ({response.status_code}).",
                )
        except Exception as e:
            return format_html(
                '<span title="{}">⛔</span>',
                f"{label}: " + str(_("erro ao contactar o plugin")) + f" — {e}.",
            )

    @display(description=_("Local SUAP"))
    def checked_local_suap(self, obj):
        return self._integration_badge(
            obj,
            obj.local_suap_active,
            "local_suap_token",
            "/local/suap/api/index.php?health",
            "Local SUAP",
        )

    @display(description=_("Tool SGA"))
    def checked_tool_sga(self, obj):
        return self._integration_badge(
            obj,
            obj.tool_sga_active,
            "tool_sga_token",
            "/admin/tool/sga/api/index.php?health",
            "Tool SGA",
        )


class ReenvioFilter(SimpleListFilter):
    """Separa as sincronizações comuns dos reenvios em lote e das simulações (issue #121)."""

    title = _("reenvio")
    parameter_name = "reenvio"

    def lookups(self, request, model_admin):
        return [
            ("nao", _("Não é reenvio")),
            ("real", _("Reenvio")),
            ("simulacao", _("Simulação de reenvio")),
        ]

    def queryset(self, request, queryset):
        if self.value() == "nao":
            return queryset.exclude(recebido__has_key="reenvio")
        if self.value() == "real":
            return queryset.filter(recebido__reenvio__simulacao=False)
        if self.value() == "simulacao":
            return queryset.filter(recebido__reenvio__simulacao=True)
        return queryset


class AlunosSemEmailFilter(SimpleListFilter):
    """Diários recebidos com aluno sem nenhum e-mail (chamado SUAP 560946)."""

    title = _("alunos sem e-mail")
    parameter_name = "sem_email"

    def lookups(self, request, model_admin):
        return [("sim", _("Com aluno sem e-mail"))]

    def queryset(self, request, queryset):
        if self.value() == "sim":
            return queryset.filter(id__in=ids_com_alunos_sem_email())
        return queryset


def resumo_reenvio(solicitacao: Solicitacao) -> dict:
    """Decisão do Moodle por usuário (``respondido.reenvio``), agrupada para a página de resultado."""
    respondido = solicitacao.respondido if isinstance(solicitacao.respondido, dict) else {}
    decisoes = respondido.get("reenvio") or {}
    if not isinstance(decisoes, dict):
        decisoes = {}
    contagem: dict[str, int] = {}
    for decisao in decisoes.values():
        contagem[decisao] = contagem.get(decisao, 0) + 1
    return {
        "solicitacao": solicitacao,
        "sucesso": solicitacao.status == Solicitacao.Status.SUCESSO,
        "erro": respondido.get("error", ""),
        "contagem": sorted(contagem.items()),
        "usuarios": sorted(decisoes.items()),
        "moodle_ignorou": solicitacao.status == Solicitacao.Status.SUCESSO and "reenvio" not in respondido,
    }


@register(Solicitacao)
class SolicitacaoAdmin(BaseModelAdmin):
    list_display = ("solicitacao",)
    list_display_links = None
    change_list_template = "admin/integrador/solicitacao/change_list.html"
    actions = ["simular_reenvio", "reenviar_diario", "listar_alunos_sem_email"]
    list_filter = (
        ReenvioFilter,
        AlunosSemEmailFilter,
        "operacao",
        "tipo",
        "ambiente",
        "status",
        "status_code",
        "campus_sigla",
    )

    search_fields = ["diario_codigo", "diario_id"]
    date_hierarchy = "timestamp"
    ordering = ("-timestamp",)

    def has_reenviar_permission(self, request):
        return request.user.has_perm("integrador.pode_reenviar_diario")

    def get_object_tool_actions(self, request):
        return super().get_object_tool_actions(request) + [
            ObjectToolSpec(
                label=_("Reenvio por campus"),
                handler="planejar_reenvio",
                icon="fas fa-redo",
                permission="integrador.pode_reenviar_diario",
                admin=self,
            )
        ]

    def planejar_reenvio_customview(self, request):
        """Equivale a ``reenvia_diarios --campus X --dry-run``; o POST simula ou reenvia tudo em segundo plano."""
        if not self.has_reenviar_permission(request):
            raise PermissionDenied
        dados = request.POST if request.method == "POST" else request.GET
        campus = (dados.get("campus") or "").strip().upper()
        ambiente = dados.get("ambiente") or ""
        desde = dados.get("desde") or ""
        erro = ""
        diarios = []
        if campus:
            try:
                ambiente_id = int(ambiente) if ambiente else None
                desde_data = date.fromisoformat(desde) if desde else None
            except ValueError:
                erro = _("Ambiente ou data inválidos.")
            else:
                diarios = [
                    d for d in ultimos_diarios(campus, ambiente_id, desde_data) if d.ambiente.can_send_to_local_suap
                ]
        if request.method == "POST" and diarios and not erro:
            simulacao = dados.get("modo") != "reenviar"
            reenvia_lote_em_segundo_plano([d.id for d in diarios], simulacao, request.build_absolute_uri("/"))
            self.message_user(
                request,
                _("%(total)d diário(s) do campus %(campus)s em %(modo)s, em segundo plano. Acompanhe por esta lista.")
                % {
                    "total": len(diarios),
                    "campus": campus,
                    "modo": _("simulação") if simulacao else _("reenvio"),
                },
                messages.SUCCESS,
            )
            filtro = "simulacao" if simulacao else "real"
            return redirect(f"{reverse('admin:integrador_solicitacao_changelist')}?reenvio={filtro}")
        campi = (
            Solicitacao.objects.filter(operacao=Solicitacao.Operacao.SYNC_UP_DIARIO)
            .exclude(campus_sigla__isnull=True)
            .exclude(campus_sigla="")
            .values_list("campus_sigla", flat=True)
            .distinct()
            .order_by("campus_sigla")
        )
        return render(
            request,
            "integrador/reenvio_planejar.html",
            context={
                **self.admin_site.each_context(request),
                "title": _("Reenvio por campus"),
                "opts": self.model._meta,
                "campi": list(campi),
                "ambientes": Ambiente.objects.order_by("nome"),
                "campus": campus,
                "ambiente": ambiente,
                "desde": desde,
                "erro": erro,
                "diarios": diarios,
                "pesquisou": bool(campus),
            },
        )

    @action(description=_("Simular reenvio (não grava no Moodle)"), permissions=["reenviar"])
    def simular_reenvio(self, request, queryset):
        return self._reenvia(request, queryset, simulacao=True)

    @action(description=_("Reenviar diário ao Moodle"), permissions=["reenviar"])
    def reenviar_diario(self, request, queryset):
        return self._reenvia(request, queryset, simulacao=False)

    @action(description=_("Listar alunos sem e-mail"), permissions=["view"])
    def listar_alunos_sem_email(self, request, queryset):
        """Uma linha por aluno sem e-mail (matrícula), com o campus e os diários em que aparece."""
        alunos: dict[str, dict] = {}
        for solicitacao in queryset.filter(id__in=ids_com_alunos_sem_email()).order_by("id"):
            for aluno in alunos_sem_email(solicitacao.recebido):
                matricula = str(aluno.get("matricula") or "").strip() or "?"
                linha = alunos.setdefault(
                    matricula,
                    {
                        "matricula": matricula,
                        "nome": aluno.get("nome") or "",
                        "campus": set(),
                        "diarios": {},
                    },
                )
                linha["campus"].add(solicitacao.campus_sigla or "")
                linha["diarios"][solicitacao.diario_codigo or str(solicitacao.diario_id or "")] = solicitacao.id
        linhas = sorted(
            alunos.values(),
            key=lambda a: (sorted(a["campus"]), a["nome"], a["matricula"]),
        )
        for linha in linhas:
            linha["campus"] = ", ".join(sorted(c for c in linha["campus"] if c))
            linha["diarios"] = sorted(linha["diarios"].items())
        return render(
            request,
            "integrador/alunos_sem_email.html",
            context={
                **self.admin_site.each_context(request),
                "title": _("Alunos sem e-mail"),
                "opts": self.model._meta,
                "alunos": linhas,
            },
        )

    def _reenvia(self, request, queryset, simulacao: bool):
        """Reenvia os diários marcados e mostra a decisão do Moodle por usuário."""
        originais = {}
        for solicitacao in queryset.select_related("ambiente"):
            if solicitacao.operacao != Solicitacao.Operacao.SYNC_UP_DIARIO or not solicitacao.recebido:
                continue
            original = original_de(solicitacao)
            if original.ambiente and original.ambiente.can_send_to_local_suap:
                originais[original.id] = original
        if not originais:
            self.message_user(
                request,
                _("Nenhum diário marcado pode ser reenviado."),
                messages.WARNING,
            )
            return None
        if len(originais) > LIMITE_ADMIN:
            self.message_user(
                request,
                _("Marque no máximo %(limite)d diários por vez.") % {"limite": LIMITE_ADMIN},
                messages.ERROR,
            )
            return None
        site_url = request.build_absolute_uri("/")
        resultados = [
            resumo_reenvio(reenvia_diario(original, sincronizado_em(original), simulacao, site_url))
            for original in originais.values()
        ]
        return render(
            request,
            "integrador/reenvio_resultado.html",
            context={
                **self.admin_site.each_context(request),
                "title": (_("Simulação de reenvio") if simulacao else _("Reenvio de diários")),
                "simulacao": simulacao,
                "resultados": resultados,
                "opts": self.model._meta,
            },
        )

    def get_queryset(self, request):
        """Otimiza queryset para evitar N+1 queries ao acessar ForeignKey 'ambiente'."""
        return super().get_queryset(request).select_related("ambiente")

    class SolicitacaoAdminForm(ModelForm):
        class Meta:
            model = Solicitacao
            widgets = {
                "recebido": JSONEditorWidget(),
                "enviado": JSONEditorWidget(),
                "respondido": JSONEditorWidget(),
            }
            fields = "__all__"
            readonly_fields = ["timestamp"]

    formfield_overrides = {JSONField: {"widget": JSONEditorWidget}}
    form = SolicitacaoAdminForm

    @display(description=_("Solicitação"), ordering="timestamp")
    def solicitacao(self, obj: Solicitacao) -> str:
        """Item da lista (list item do dsgovbr): selos, título, contexto, links, data e ações."""
        return render_to_string("integrador/solicitacao_item.html", self._contexto_item(obj))

    def _contexto_item(self, obj: Solicitacao) -> dict:
        recebido = obj.recebido if isinstance(obj.recebido, dict) else {}
        respondido = obj.respondido if isinstance(obj.respondido, dict) else {}
        turma = (recebido.get("turma") or {}).get("codigo")
        componente = recebido.get("componente") or recebido.get("diario") or {}
        nome_componente = " ".join(
            filter(
                None, [componente.get("sigla"), componente.get("descricao_historico") or componente.get("descricao")]
            )
        )
        titulo = " · ".join(filter(None, [turma or obj.diario_codigo, nome_componente]))
        if not titulo:
            titulo = _("Diário #%s") % obj.diario_id if obj.diario_id else str(obj.pk)

        alunos = recebido.get("alunos") or []
        professores = [p.get("nome") for p in recebido.get("professores") or [] if p.get("nome")]
        meta = [
            obj.campus_sigla or (recebido.get("campus") or {}).get("sigla"),
            str(obj.ambiente) if obj.ambiente_id else None,
            (recebido.get("curso") or {}).get("nome"),
            ngettext("%d aluno", "%d alunos", len(alunos)) % len(alunos) if alunos else None,
            (_("Prof. %s") % ", ".join(professores)) if professores else None,
        ]
        falha = obj.status == Solicitacao.Status.FALHA
        return {
            "obj": obj,
            "titulo": titulo,
            "situacao": obj.get_status_display(),
            "situacao_classe": {
                Solicitacao.Status.SUCESSO: "text-bg-success",
                Solicitacao.Status.FALHA: "text-bg-danger",
                Solicitacao.Status.PROCESSANDO: "text-bg-info",
            }.get(obj.status, "text-bg-secondary"),
            "operacao": obj.get_operacao_display(),
            "meta": [parte for parte in meta if parte],
            "links": self._links(obj, respondido),
            "falha": falha,
            "erro": self._mensagem_erro(respondido) if falha else "",
            "hora": localtime(obj.timestamp).strftime("%d/%m/%Y %H:%M") if obj.timestamp else None,
            "ver_url": reverse("admin:integrador_solicitacao_change", args=[obj.pk]),
            "sync_url": (
                reverse("admin:integrador_solicitacao_sync", args=[obj.pk])
                if obj.operacao == Solicitacao.Operacao.SYNC_UP_DIARIO
                else None
            ),
        }

    @staticmethod
    def _mensagem_erro(respondido: dict) -> str:
        """Texto do erro; o Moodle às vezes devolve ``{"error": ..., "error_message": ...}`` dentro de ``error``."""
        erro = respondido.get("error") or respondido.get("erro") or ""
        if isinstance(erro, dict):
            erro = erro.get("error_message") or erro.get("error") or ""
        return str(erro)

    def _links(self, obj: Solicitacao, respondido: dict) -> list[dict]:
        """Mesmos links da antiga coluna "Links": sala no Moodle, coordenação, diário no SUAP e sincronização."""
        busca = (
            f"{obj.ambiente.base_url}/course/management.php?search={obj.diario_codigo}"
            if obj.diario_codigo and obj.ambiente_id
            else None
        )
        links = [
            {"url": respondido.get("url") or busca, "texto": _("Sala no Moodle")},
            {"url": respondido.get("url_sala_coordenacao") or busca, "texto": _("Sala de coordenação")},
            {
                "url": f"{settings.SUAP_BASE_URL}/edu/meu_diario/{obj.diario_id}/1/" if obj.diario_id else None,
                "texto": _("Diário no SUAP"),
            },
            {"url": respondido.get("sincronizacao_url"), "texto": _("Sincronização no Moodle"), "nova_aba": True},
        ]
        return [link for link in links if link["url"]]

    def get_urls(self):
        def wrap(view):
            def wrapper(*args, **kwargs):
                return self.admin_site.admin_view(view)(*args, **kwargs)

            wrapper.model_admin = self
            return update_wrapper(wrapper, view)

        info = self.model._meta.app_label, self.model._meta.model_name
        return [
            path(
                "<path:object_id>/sync_moodle/",
                wrap(self.sync_moodle_view),
                name="%s_%s_sync" % info,
            )
        ] + super().get_urls()

    @transaction.atomic
    def sync_moodle_view(self, request, object_id, form_url="", extra_context=None):
        original = get_object_or_404(Solicitacao, pk=object_id)
        solicitacao = Solicitacao.objects.create(
            ambiente=original.ambiente,
            campus_sigla=original.campus_sigla,
            diario_codigo=original.diario_codigo,
            diario_id=original.diario_id,
            operacao=original.operacao,
            tipo=original.tipo,
            recebido=original.recebido,
        )

        solicitacao.site_url = request.build_absolute_uri("/")
        try:
            respondido = Suap2LocalSuapBroker(solicitacao).sync_up_enrolments()
            if not respondido:
                raise ValueError("Erro desconhecido")
            solicitacao.respondido = respondido
            solicitacao.status = Solicitacao.Status.SUCESSO
            solicitacao.status_code = "200"
            solicitacao.save()
            return HttpResponseRedirect(reverse("admin:integrador_solicitacao_changelist"))
        except Exception as e:
            solicitacao.status = Solicitacao.Status.FALHA
            solicitacao.status_code = getattr(e, "code", "500")
            solicitacao.save()
            logger.exception(f"Error while syncing Moodle for Solicitacao {getattr(original, 'id', '-')}. ERROR: {e}")
            return render(
                request,
                "integrador/sync_error.html",
                context={"error_cause": str(e), "solicitacao": original},
                status=200,
            )
