"""Compila no build o SCSS do tema dsgovbr (issue #129).

O ``{% compress css %}`` do dsgovbr gera ``CACHE/css/<hash>.css`` em ``COMPRESS_ROOT`` na primeira página. Em
produção o WhiteNoise só serve o que existe ao subir e ``/app/static`` não é gravável; por isso o arquivo é gerado
aqui, na imagem. Em execução o compressor calcula o mesmo nome, encontra o arquivo e não grava nada.
O ``manage.py compress`` (modo offline) não serve: ele renderiza todos os templates e quebra nos de terceiros.
"""

from django.core.management.base import BaseCommand
from django.template import engines
from django.test.utils import override_settings

# Mesmo bloco de dsgovbr/templates/dsgovbr/base.html.
BLOCO = (
    "{% load static compress %}{% compress css %}"
    '<link rel="stylesheet" type="text/x-scss" href="{% static \'dsgovbr/scss/dsgovbr.scss\' %}" />'
    "{% endcompress %}"
)


class Command(BaseCommand):
    help = "Compila o SCSS do tema dsgovbr para COMPRESS_ROOT (CACHE/css), para servir sem compilar em execução."

    def handle(self, *args, **options):
        with override_settings(COMPRESS_ENABLED=True, COMPRESS_OFFLINE=False):
            html = engines["django"].from_string(BLOCO).render({})
        self.stdout.write(html.strip())
