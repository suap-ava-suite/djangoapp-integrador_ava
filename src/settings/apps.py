from sc4py.env import env_as_list

THIRD_APPS = env_as_list(
    "THIRD_APPS",
    [
        "import_export",
        "simple_history",
        # "sass_processor",
        "django_json_widget",
        "django_extensions",
        "django_rule_engine",
        "django_suap_auth",
        "django_suap_auth.profile",
    ],
)
DJANGO_APPS = [
    f"django.contrib.{x}"
    for x in [
        "auth",
        "contenttypes",
        "sessions",
        "messages",
        "staticfiles",
        "humanize",
    ]
] + ["django.forms"]
MY_APPS = [
    x for x in env_as_list("MY_APPS", ["cohort", "integrador", "dashboard", "base", "health"]) if x != "security"
]
HACK_APPS = env_as_list("HACK_APPS", ["hacks"])
# Tema dsgovbr (>= 8): DSGovBRConfig antes dos demais, para os templates do tema vencerem os do admin, e
# DSGovBrAdminConfig no lugar de django.contrib.admin. "compressor" compila o SCSS do tema.
DSGOVBR_APPS = ["dsgovbr.apps.DSGovBRConfig", "dsgovbr.apps.DSGovBrAdminConfig", "compressor"]
INSTALLED_APPS = [app for app in (MY_APPS + DSGOVBR_APPS + THIRD_APPS + DJANGO_APPS + HACK_APPS) if app != "security"]
