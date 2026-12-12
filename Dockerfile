ARG BASEIMAGE=v6.0.8.50


#########################
# Development stage
########################################################################
FROM ctezlifrn/avaintegrationbase:$BASEIMAGE AS development

RUN uv pip uninstall --system dsgovbr
RUN uv pip install --system \
                    black ruff doc8 pytest pytest-django pytest-cov python-dotenv pytest-coverage-gate \
                    Werkzeug django-debug-toolbar debugpy ipython
COPY src /app/src
WORKDIR /app/src
RUN mkdir -p /app/static \
    && python manage.py collectstatic --noinput \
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
FROM ctezlifrn/avaintegrationbase:$BASEIMAGE AS production

COPY --chown=root:app --from=development /app /app

# Versão exibida pelo sistema, gravada a partir da tag no CI (qa.yml).
ARG PROJECT_VERSION=dev
ENV PROJECT_VERSION=$PROJECT_VERSION

USER app
EXPOSE 8000
WORKDIR /app/src
CMD  ["gunicorn" ]
