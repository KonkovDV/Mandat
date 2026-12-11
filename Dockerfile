# Образ закреплён по дайджесту: новая версия ставится вручную вместе с прогоном тестов и Trivy.
# Образ от 09.12.2026: в нём уже исправлены glibc 2.41-12+deb13u6, OpenSSL 3.5.10-1~deb13u1, zlib1g
# и libzstd1, поэтому отдельного шага apt-get нет. Версии пакетов сверены по SBOM образа с отчётом Trivy.
FROM python:3.15-slim@sha256:41ffdbb4535cfbbf0217721cee1e491b961b3e72f2bd53b5504317a11f3ad381

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements/pip.lock requirements/runtime.lock requirements/build.lock ./requirements/
# Зависимости и сборочный бэкенд (setuptools) только из lock-файлов с хешами (SLSA Build);
# сам пакет собирается без изоляции, поэтому pip не скачивает незакреплённый setuptools.
RUN pip install --require-hashes -r requirements/pip.lock \
    && pip install --require-hashes -r requirements/runtime.lock -r requirements/build.lock
COPY pyproject.toml README.md LICENSE NOTICE.md ./
COPY src ./src
COPY examples ./examples
# pip и setuptools в образе после установки не нужны, а pip несёт вендоренные копии библиотек
# (urllib3, msgpack, pkg_resources из setuptools 70.3), которые Trivy справедливо считает уязвимыми.
# Колесо собирается локально, ставится как файл .whl без зависимостей: Scorecard Pinned-Dependencies
# считает такую установку закреплённой (у локального каталога «.» хеша нет).
RUN pip wheel --no-deps --no-build-isolation --wheel-dir /opt/wheels . \
    && pip install --no-deps /opt/wheels/mandat-*.whl \
    && rm -rf /opt/wheels build src/*.egg-info \
    && python -m pip uninstall -y setuptools pip \
    && useradd --create-home --uid 10001 mandat && mkdir -p /app/var && chown mandat /app/var

USER mandat
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["mandat", "serve", "--host", "0.0.0.0", "--port", "8000"]
