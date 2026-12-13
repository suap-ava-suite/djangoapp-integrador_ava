ARG BASEIMAGE=v6.0.8.50


#########################
# Base stage
########################################################################
FROM ctezlifrn/avaintegrationbase:$BASEIMAGE AS base

# Tema dsgovbr 8.x (ações em lote por POST) por cima do 5.2.4 da imagem base, até o metapackage atualizar.
COPY requirements-tema.txt /tmp/requirements-tema.txt
# libsass não tem wheel para arm64: compila com gcc/g++, removidos em seguida.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc g++ \
    && uv pip uninstall --system dsgovbr \
    && uv pip install --system -r /tmp/requirements-tema.txt \
    && apt-get purge -y --auto-remove gcc g++ \
    && rm -rf /var/lib/apt/lists/*


#########################
# Development stage
########################################################################
FROM base AS development

RUN uv pip install --system \
                    black ruff doc8 pytest pytest-django pytest-cov python-dotenv pytest-coverage-gate \
                    Werkzeug django-debug-toolbar debugpy ipython
COPY src /app/src
WORKDIR /app/src
RUN mkdir -p /app/static \
    && python manage.py collectstatic --noinput \
    && DJANGO_CACHES_DEFAULT_BACKEND=django.core.cache.backends.dummy.DummyCache python manage.py compila_tema \
    && ls -l /app/static \
    && find /app -type d -name "__pycache__" -exec rm -rf {} + \
    && find /usr/local/lib/python3.14/site-packages/ -type d -name "__pycache__" -exec rm -rf {} +

USER app
EXPOSE 8000
WORKDIR /app/src
CMD  ["python", "manage.py", "runserver_plus", "0.0.0.0:8000"]


#########################
# Production stage
########################################################################
FROM base AS production

COPY --chown=root:app --from=development /app /app

# Versão exibida pelo sistema, gravada a partir da tag no CI (qa.yml).
ARG PROJECT_VERSION=dev
ENV PROJECT_VERSION=$PROJECT_VERSION

USER app
EXPOSE 8000
WORKDIR /app/src
CMD  ["gunicorn" ]
