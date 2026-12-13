# -*- coding: utf-8 -*-
from sc4py.env import env, env_as_bool, env_as_list

ALLOWED_HOSTS = env_as_list("DJANGO_ALLOWED_HOSTS", ["integrador"] if env_as_bool("DJANGO_DEBUG", True) else [])
WSGI_APPLICATION = env("DJANGO_WSGI_APPLICATION", "wsgi.application")
USE_X_FORWARDED_HOST = env_as_bool("DJANGO_USE_X_FORWARDED_HOST", True)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
ROOT_URLCONF = env("DJANGO_ROOT_URLCONF", "urls")
# https://docs.djangoproject.com/en/5.0/howto/static-files/
ROOT_URL_PATH = env("DJANGO_ROOT_URL_PATH", "")
STATIC_URL = env("DJANGO_STATIC_URL", "/static/")
STATIC_ROOT = env("DJANGO_STATIC_ROOT", "/app/static")
MEDIA_URL = env("DJANGO_MEDIA_URL", "/media/")
MEDIA_ROOT = env("DJANGO_MEDIA_ROOT", "/app/media")

# django-compressor (SCSS do tema dsgovbr). O CSS é gerado no build (manage.py compila_tema).
STATICFILES_FINDERS = [
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
    "compressor.finders.CompressorFinder",
]
COMPRESS_PRECOMPILERS = (("text/x-scss", "django_libsass.SassCompiler"),)
COMPRESS_ROOT = env("DJANGO_COMPRESS_ROOT", STATIC_ROOT)
