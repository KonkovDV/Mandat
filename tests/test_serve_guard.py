"""mandat serve не стартует без доступа: ни токена, ни пользователей."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from conftest import random_key

from mandat import cli
from mandat.api.principals import access_problem, hash_token
from mandat.services.env_policy import key_problem


def test_serve_refuses_without_token_and_users(monkeypatch, capsys):
    monkeypatch.delenv("MANDAT_API_TOKEN", raising=False)
    monkeypatch.delenv("MANDAT_API_USERS", raising=False)
    assert cli.main(["serve"]) == 2
    assert "MANDAT_API_USERS" in capsys.readouterr().err


def test_serve_refuses_broken_users(monkeypatch):
    monkeypatch.delenv("MANDAT_API_TOKEN", raising=False)
    monkeypatch.setenv("MANDAT_API_USERS", '[{"name": "a"}]')
    assert "не читается" in (access_problem() or "")


def test_either_token_or_users_is_enough(monkeypatch):
    monkeypatch.delenv("MANDAT_API_USERS", raising=False)
    monkeypatch.setenv("MANDAT_API_TOKEN", "secret")
    assert access_problem() is None
    monkeypatch.delenv("MANDAT_API_TOKEN")
    users = [{"name": "a", "role": "admin", "token_sha256": hash_token("t")}]
    monkeypatch.setenv("MANDAT_API_USERS", json.dumps(users))
    assert access_problem() is None


def test_compose_does_not_demand_only_the_token(root):
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "MANDAT_API_TOKEN:?" not in compose
    assert "MANDAT_API_USERS" in compose


STRONG = random_key("strong")


def _access(monkeypatch):
    monkeypatch.delenv("MANDAT_API_USERS", raising=False)
    monkeypatch.setenv("MANDAT_API_TOKEN", STRONG)


@pytest.mark.parametrize("env", ["pilot", "prod", "unknown"])
@pytest.mark.parametrize(
    ("journal", "pii", "missing"),
    [
        (None, None, ("MANDAT_JOURNAL_KEY", "MANDAT_PII_KEY")),
        (STRONG, None, ("MANDAT_PII_KEY",)),
        (None, STRONG, ("MANDAT_JOURNAL_KEY",)),
        ("short", STRONG, ("MANDAT_JOURNAL_KEY",)),
    ],
)
def test_serve_refuses_protected_mode_without_keys(monkeypatch, capsys, env, journal, pii, missing):
    _access(monkeypatch)
    monkeypatch.setenv("MANDAT_ENV", env)
    for name, value in (("MANDAT_JOURNAL_KEY", journal), ("MANDAT_PII_KEY", pii)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    assert cli.main(["serve"]) == 2
    err = capsys.readouterr().err
    for name in missing:
        assert name in err


@pytest.mark.parametrize("env", ["pilot", "prod"])
def test_key_check_passes_with_keys(monkeypatch, env):
    monkeypatch.setenv("MANDAT_ENV", env)
    monkeypatch.setenv("MANDAT_JOURNAL_KEY", STRONG)
    monkeypatch.setenv("MANDAT_PII_KEY", STRONG)
    monkeypatch.setenv("MANDAT_STORE_KEY", random_key("store"))
    assert key_problem() is None


@pytest.mark.parametrize("env", ["demo", "dev", "test"])
def test_key_check_skipped_in_keyless_modes(monkeypatch, env):
    monkeypatch.setenv("MANDAT_ENV", env)
    monkeypatch.delenv("MANDAT_JOURNAL_KEY", raising=False)
    monkeypatch.delenv("MANDAT_PII_KEY", raising=False)
    assert key_problem() is None


def test_compose_requires_explicit_env(root):
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "MANDAT_ENV:?" in compose
    assert "MANDAT_ENV:-demo" not in compose


def test_compose_follows_cis_limits(root):
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    for needle in ("cap_drop:", "- ALL", "pids_limit:", "mem_limit:", "read_only: true", "no-new-privileges:true"):
        assert needle in compose


def test_server_options_bound_concurrency(monkeypatch):
    monkeypatch.delenv("MANDAT_API_MAX_CONCURRENCY", raising=False)
    options = cli.server_options()
    assert options["limit_concurrency"] == 64
    assert options["server_header"] is False and options["proxy_headers"] is False
    monkeypatch.setenv("MANDAT_API_MAX_CONCURRENCY", "16")
    assert cli.server_options()["limit_concurrency"] == 16
    monkeypatch.setenv("MANDAT_API_MAX_CONCURRENCY", "-1")
    assert cli.server_options()["limit_concurrency"] == 64


def test_build_backend_is_hash_pinned():
    """Setuptools из lock-файла с хешами, сборка без изоляции — pip ничего не скачивает сам."""
    root = Path(__file__).resolve().parents[1]
    docker = (root / "Dockerfile").read_text(encoding="utf-8")
    ci = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    lock = (root / "requirements" / "build.lock").read_text(encoding="utf-8")
    assert "-r requirements/build.lock" in docker and "--no-build-isolation --wheel-dir /opt/wheels ." in docker
    assert "pip install --no-deps /opt/wheels/mandat-*.whl" in docker
    assert "-r requirements/build.lock" in ci and "--no-build-isolation -e ." in ci
    assert "setuptools==" in lock and "--hash=sha256:" in lock


def test_every_pip_install_is_hash_pinned():
    """Pip и инструменты CI — тоже из lock-файлов с хешами; незакреплённых установок нет."""
    import re

    root = Path(__file__).resolve().parents[1]
    files = [".github/workflows/ci.yml", "Dockerfile", "run-demo.sh", "run-demo.ps1", "Makefile"]
    for name in files:
        text = (root / name).read_text(encoding="utf-8")
        for line in text.splitlines():
            if re.search(r"pip(\.exe)?\s+install|-m pip install", line) and not line.lstrip().startswith("#"):
                assert "--require-hashes" in line or "--no-deps" in line, f"{name}: {line.strip()}"
        if name != "Makefile":
            assert "pip.lock" in text or name == "Dockerfile" and "pip.lock" in text, name
    for lock in ("pip.lock", "tools.lock", "build.lock"):
        assert "--hash=sha256:" in (root / "requirements" / lock).read_text(encoding="utf-8")


def test_runtime_image_drops_pip():
    """CI docker/Trivy: вендоренные в pip urllib3/msgpack/pkg_resources не попадают в образ."""
    docker = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "pip uninstall -y setuptools pip" in docker


@pytest.mark.parametrize("value", ["0", "false", "off"])
def test_status_check_cannot_be_turned_off_in_pilot(monkeypatch, value, tmp_path, capsys):
    """В pilot переключатель не выключает проверку статуса, а serve и attest-verify видят ошибку конфигурации."""
    from datetime import UTC, datetime

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from mandat.audit import attestation
    from mandat.services.env_policy import require_attestation_status

    key = Ed25519PrivateKey.generate()
    cred = attestation.issue({"verdict": "confirmed", "profile": "strict"}, key)
    monkeypatch.setenv("MANDAT_ENV", "pilot")
    monkeypatch.setenv("MANDAT_REQUIRE_ATTESTATION_STATUS", value)
    with pytest.raises(ValueError, match="выключить нельзя"):
        require_attestation_status()
    problems = attestation.validate_attestation(cred, [key.public_key()], now=datetime.now(UTC))
    assert any("выключить нельзя" in p for p in problems)
    assert any("каталог статусов не передан" in p for p in problems)
    _access(monkeypatch)
    monkeypatch.setenv("MANDAT_JOURNAL_KEY", STRONG)
    monkeypatch.setenv("MANDAT_PII_KEY", STRONG)
    assert cli.main(["serve"]) == 2
    assert "выключить нельзя" in capsys.readouterr().err
    path = tmp_path / "cred.json"
    path.write_text(attestation.dump(cred), encoding="utf-8")
    public = attestation.public_key_multibase(key)
    assert cli.main(["attest-verify", str(path), "--public-key", public]) == 2
    assert "выключить нельзя" in capsys.readouterr().err


def test_status_switch_still_works_on_the_stand(monkeypatch):
    from mandat.services.env_policy import require_attestation_status

    monkeypatch.setenv("MANDAT_ENV", "demo")
    monkeypatch.setenv("MANDAT_REQUIRE_ATTESTATION_STATUS", "0")
    assert require_attestation_status() is False
    monkeypatch.setenv("MANDAT_REQUIRE_ATTESTATION_STATUS", "1")
    assert require_attestation_status() is True
    monkeypatch.setenv("MANDAT_ENV", "pilot")
    assert require_attestation_status() is True
    monkeypatch.delenv("MANDAT_REQUIRE_ATTESTATION_STATUS")
    assert require_attestation_status() is True


def test_trusted_proxy_gives_each_client_its_own_address(monkeypatch):
    """За nginx стенда служба видела всех клиентов адресом 127.0.0.1: лимиты консоли по адресу (новые сессии,
    прогон, модель) были общими, и один клиент выбирал их за всех. От доверенного прокси адрес — из X-Forwarded-For,
    от остальных заголовок не читается; «*» и не адрес IP — ошибка старта."""
    import asyncio

    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    monkeypatch.delenv("MANDAT_TRUSTED_PROXIES", raising=False)
    assert cli.server_options()["proxy_headers"] is False
    monkeypatch.setenv("MANDAT_TRUSTED_PROXIES", "127.0.0.1")
    options = cli.server_options()
    assert options["proxy_headers"] is True and options["forwarded_allow_ips"] == ["127.0.0.1"]
    seen: list[str] = []

    async def app(scope, receive, send):
        seen.append(scope["client"][0])

    proxied = ProxyHeadersMiddleware(app, trusted_hosts=options["forwarded_allow_ips"])
    for peer in ("127.0.0.1", "198.51.100.7"):
        scope = {"type": "http", "client": (peer, 5000), "headers": [(b"x-forwarded-for", b"203.0.113.5")]}
        asyncio.run(proxied(scope, None, None))
    assert seen == ["203.0.113.5", "198.51.100.7"]
    for bad in ("*", "10.0.0.0/33", "nginx"):
        monkeypatch.setenv("MANDAT_TRUSTED_PROXIES", bad)
        with pytest.raises(ValueError, match="MANDAT_TRUSTED_PROXIES"):
            cli.server_options()


def test_stand_nginx_overwrites_client_address_and_env_file_is_private_from_creation(root):
    script = (root / "scripts" / "deploy_stand.sh").read_text(encoding="utf-8")
    # Служба верит X-Forwarded-For только от nginx, и nginx его перезаписывает: присланный клиентом не проходит.
    assert "MANDAT_TRUSTED_PROXIES=127.0.0.1" in script
    assert "proxy_set_header X-Forwarded-For \\$remote_addr;" in script
    # Ключ модели не лежит ни секунды в файле с правами по умолчанию.
    assert '(umask 077 && cat > "$ENV_FILE" <<ENV' in script
    assert script.index('chown root:root "$ENV_FILE" && chmod 600 "$ENV_FILE"') < script.index("MANDAT_LLM_API_KEY=")


def test_gateway_template_answers_cors_only_for_its_own_domain(root):
    """Шлюз стенда отвечал Access-Control-Allow-Origin: *. Спецификация разрешает только страницу самого шлюза."""
    spec = (root / "deploy" / "yandex-api-gateway.yaml").read_text(encoding="utf-8").splitlines()
    start = spec.index("x-yc-apigateway:")
    block = [line.strip() for line in spec[start + 1 :] if line.startswith("  ")][:6]
    assert block == [
        "cors:",
        "origin: 'https://<GATEWAY_DOMAIN>'",
        "methods: ['GET', 'HEAD', 'POST']",
        "allowedHeaders: ['Content-Type']",
        "credentials: false",
        "maxAge: 600",
    ]
    assert spec[start + 7] == "paths:" and "*" not in "".join(block)
    stand = (root / "docs" / "STAND.md").read_text(encoding="utf-8")
    assert "<GATEWAY_DOMAIN>" in stand and "Origin: https://evil.example" in stand


def _deploy(root) -> str:
    return (root / "scripts" / "deploy_stand.sh").read_text(encoding="utf-8")


def _heredoc(script: str, opener: str, terminator: str) -> str:
    start = script.index(opener)
    body = script[script.index("\n", start) + 1 :]
    return body[: body.index(f"\n{terminator}\n") + 1]


def test_stand_unit_has_a_memory_ceiling_and_the_pii_key_is_generated(root):
    script = _deploy(root)
    assert (
        "MEMORY_HIGH=${MANDAT_STAND_MEMORY_HIGH:-800M}" in script
        and "MEMORY_MAX=${MANDAT_STAND_MEMORY_MAX:-1G}" in script
    )
    assert "MemoryHigh=$MEMORY_HIGH" in script and "MemoryMax=$MEMORY_MAX" in script
    assert "grep -q '^MANDAT_PII_KEY=' \"$ENV_FILE\"" in script and "openssl rand -hex 32" in script


def test_stand_nginx_config_is_tested_and_restored_on_failure(root):
    script = _deploy(root)
    test = script.index("if ! nginx -t -q; then")
    assert script.index("nginx_restore", test) < script.index('die "новая настройка nginx', test)
    limits = _heredoc(script, 'cat > "$LIMITS_CONF" <<NGINX', "NGINX")
    assert '"~(?s)^(?<net>.{8}).{8}\\$" \\$net;' in limits, "ключ лимитов IPv6 — сеть /64"
    assert "zone=mandat_medium" in limits and "limit_conn_zone \\$mandat_client" in limits
    site = _heredoc(script, 'cat > "$SITE" <<NGINX', "NGINX")
    assert (
        "client_header_timeout 10s;" in site and "client_body_timeout 10s;" in site and "limit_conn mandat_conn" in site
    )
    assert "location ~ ^/console/api/(check|session)\\$" in site and "include $BANNED_DIR/*.conf;" in site


def test_stand_never_prints_the_gateway_secret_and_examples_carry_no_keys(root):
    script = _deploy(root)
    secret = ("$GATEWAY_SECRET", "$MANDAT_STAND_GATEWAY_SECRET")
    printed = [
        line.strip()
        for line in script.splitlines()
        if ("echo" in line or "printf" in line) and any(name in line for name in secret)
    ]
    # Секрет пишется только в файлы с правами 600 и в stdin curl (заголовок -H @-), на экран — никогда.
    assert printed == [
        'echo "MANDAT_STAND_GATEWAY_SECRET=$GATEWAY_SECRET" >> "$ENV_FILE"',
        'printf \'X-Mandat-Gateway: %s\\n\' "$MANDAT_STAND_GATEWAY_SECRET" | curl "${args[@]}" -H @-',
        "printf 'X-Mandat-Gateway: %s\\n' \"$GATEWAY_SECRET\" \\",
        'if [ -n "$GATEWAY_SECRET" ]; then printf \'MANDAT_STAND_GATEWAY_SECRET=%s\\n\' "$GATEWAY_SECRET"; fi',
    ]
    assert '} > "$WATCHDOG_ENV")' in script and '| curl -fsSI -H @- -H "Host: $DOMAIN"' in script
    stand = (root / "docs" / "STAND.md").read_text(encoding="utf-8")
    for text in (script, stand):
        assert "MANDAT_STAND_LLM_KEY=<" not in text and "MANDAT_STAND_LLM_KEY=sk-" not in text
        assert "MANDAT_STAND_GATEWAY_SECRET=<" not in text


@pytest.mark.skipif(os.name == "nt", reason="скрипт бана — bash и flock на сервере Linux")
def test_ban_helper_locks_dedupes_and_bans_ipv6_by_64(root, tmp_path):
    body = _heredoc(_deploy(root), "cat > /usr/local/sbin/mandat-stand-ban <<SH", "SH")
    helper = tmp_path / "mandat-stand-ban"
    helper.write_text(body.replace("$BANNED_DIR", str(tmp_path / "banned")).replace("\\$", "$"), encoding="utf-8")
    run = lambda *args: subprocess.run(["bash", str(helper), *args], capture_output=True, text=True)  # noqa: E731
    assert run("start", "console").returncode == 0
    for ip in ("203.0.113.7", "2001:db8::1", "203.0.113.7"):
        assert run("ban", "console", ip).returncode == 0
    banned = tmp_path / "banned" / "console.conf"
    assert banned.read_text().splitlines() == ["deny 203.0.113.7;", "deny 2001:db8::1/64;"]
    assert run("unban", "console", "203.0.113.7").returncode == 0
    assert banned.read_text().splitlines() == ["deny 2001:db8::1/64;"]
    assert run("ban", "console", "1.2.3.4;evil").returncode == 2 and run("ban", "../x", "1.2.3.4").returncode == 2
    assert "flock -w 10 9" in body and "--on-active=5" in body
