"""Хост модели из списка разрешённых проверяется и по адресу, в который он разрешился, и соединение идёт на этот адрес.

Находка U-41 аудита: список разрешённых хостов сверял только имя. Имя из списка, разрешившееся в 169.254.169.254
(служба метаданных облака) или в адрес частной сети, получало запрос с ключом модели, а второй запрос к DNS при
соединении мог вернуть уже другой адрес, чем тот, что проверяли.
"""

from __future__ import annotations

import json
import os
import socket
import ssl
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import pytest
from conftest import ROOT

from mandat.advisory import llm
from mandat.eval import synth
from mandat.intake.case_loader import load_case_inline

REAL_GETADDRINFO = socket.getaddrinfo


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MANDAT_ENV", "dev")
    monkeypatch.delenv("MANDAT_LLM_ALLOW_PRIVATE_NETWORK", raising=False)


@pytest.mark.parametrize(
    ("host", "address", "allowed"),
    [
        ("ai.api.cloud.yandex.net", "158.160.1.10", True),
        ("openrouter.ai", "2606:4700::6810:7b5f", True),
        ("127.0.0.1", "127.0.0.1", True),
        ("localhost", "::1", True),
        ("::1", "::1", True),
        ("localhost", "10.0.0.5", False),
        ("model.example", "127.0.0.1", False),
        ("127.0.0.1.nip.io", "127.0.0.1", False),
        ("model.example", "169.254.169.254", False),
        ("model.example", "fe80::1%eth0", False),
        ("model.example", "::ffff:169.254.169.254", False),
        ("model.example", "::ffff:127.0.0.1", False),
        ("model.example", "0.0.0.0", False),
        ("model.example", "224.0.0.1", False),
        ("model.example", "100.64.0.1", False),
        ("model.example", "10.0.0.5", False),
        ("model.example", "192.168.1.20", False),
        ("model.example", "fd00::5", False),
    ],
)
def test_address_rules(host: str, address: str, allowed: bool):
    assert llm.address_allowed(host, address) is allowed


def test_private_network_needs_an_explicit_flag(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MANDAT_LLM_ALLOW_PRIVATE_NETWORK", "1")
    assert llm.address_allowed("llm.bank.local", "10.0.0.5") and llm.address_allowed("llm.bank.local", "fd00::5")
    # Флаг открывает только частную сеть банка: loopback и link-local по-прежнему закрыты.
    assert not llm.address_allowed("llm.bank.local", "169.254.169.254")
    assert not llm.address_allowed("llm.bank.local", "127.0.0.1")


def _resolver(answers: dict[str, list[str]], calls: list[str]):
    def resolve(host, port, family=0, type=0, proto=0, flags=0):
        calls.append(host)
        if host not in answers:
            return REAL_GETADDRINFO(host, port, family, type, proto, flags)
        out = []
        for raw in answers[host]:
            fam = socket.AF_INET6 if ":" in raw else socket.AF_INET
            sockaddr = (raw, port, 0, 0) if fam == socket.AF_INET6 else (raw, port)
            out.append((fam, socket.SOCK_STREAM, 6, "", sockaddr))
        return out

    return resolve


def test_every_resolved_address_must_pass(monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []
    answers = {"model.example": ["158.160.1.10", "10.0.0.5"], "good.example": ["158.160.1.10", "158.160.1.11"]}
    monkeypatch.setattr(socket, "getaddrinfo", _resolver(answers, calls))
    with pytest.raises(llm.ModelAddressRefused, match="10.0.0.5"):
        llm.checked_address("model.example", 443)
    assert llm.checked_address("good.example", 443) == "158.160.1.10"


def _case():
    manifest = synth.build("ok", 1).inline_manifest()
    return load_case_inline(manifest)


def test_client_refuses_a_rebound_name_before_any_connection(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MANDAT_LLM_ALLOWED_HOSTS", "model.example")
    calls: list[str] = []
    monkeypatch.setattr(socket, "getaddrinfo", _resolver({"model.example": ["169.254.169.254"]}, calls))
    connected: list[object] = []
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kw: connected.append(args))
    client = llm.OpenAICompatClient("https://model.example/v1", "m", "key")
    with pytest.raises(OSError) as refused:
        client.complete(llm.case_charter_messages(_case()))
    assert isinstance(getattr(refused.value, "reason", None), llm.ModelAddressRefused)
    assert llm.failure_kind(refused.value) == "network"
    assert connected == [] and calls == ["model.example"]


class _Model(BaseHTTPRequestHandler):
    hosts: list[str] = []

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.hosts.append(str(self.headers["Host"]))
        reply = json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def local_model() -> Iterator[int]:
    _Model.hosts = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def test_connection_goes_to_the_checked_address_not_a_second_lookup(monkeypatch: pytest.MonkeyPatch, local_model):
    """Первый ответ DNS — loopback (проверен), второй — чужой адрес: соединение всё равно идёт на проверенный."""
    monkeypatch.setenv("MANDAT_LLM_ALLOWED_HOSTS", "localhost")
    calls: list[str] = []
    answers = iter([["127.0.0.1"], ["10.9.9.9"]])

    def rebinding(host, port, family=0, type=0, proto=0, flags=0):
        if host == "localhost":
            calls.append(host)
            return _resolver({"localhost": next(answers)}, [])(host, port, family, type, proto, flags)
        return REAL_GETADDRINFO(host, port, family, type, proto, flags)

    monkeypatch.setattr(socket, "getaddrinfo", rebinding)
    dialed: list[tuple[str, int]] = []
    real_connect = socket.create_connection

    def dial(address, *args, **kw):
        dialed.append(address)
        return real_connect(address, *args, **kw)

    monkeypatch.setattr(socket, "create_connection", dial)
    client = llm.OpenAICompatClient(f"http://localhost:{local_model}/v1", "m")
    assert client.complete(llm.case_charter_messages(_case()), timeout=5) == "{}"
    # Имя разрешено один раз, при проверке; соединение — на числовой адрес, а Host остаётся именем.
    assert calls == ["localhost"] and dialed == [("127.0.0.1", local_model)]
    assert _Model.hosts == [f"localhost:{local_model}"]


def test_tls_checks_the_certificate_of_the_name_on_the_pinned_address(monkeypatch: pytest.MonkeyPatch):
    seen: dict[str, object] = {}

    class Context(ssl.SSLContext):
        def wrap_socket(self, sock, *args, server_hostname=None, **kw):  # type: ignore[override]
            seen["server_hostname"] = server_hostname
            return sock

    monkeypatch.setattr(llm, "checked_address", lambda host, port: "158.160.1.10")
    monkeypatch.setattr(socket, "create_connection", lambda address, *a, **kw: seen.setdefault("address", address))
    conn = llm._PinnedHTTPSConnection("model.example", 443, context=Context(ssl.PROTOCOL_TLS_CLIENT))
    conn.connect()
    assert seen == {"address": ("158.160.1.10", 443), "server_hostname": "model.example"}


# --- выкладка стенда ---------------------------------------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="выкладка стенда — bash и python3 на сервере Linux")
@pytest.mark.parametrize(
    "url",
    [
        "https://openrouter.ai/api/v1",
        "https://AI.API.Cloud.Yandex.net:443/v1",
        "https://ai.api.cloud.yandex.net?x=1",
        "https://ai.api.cloud.yandex.net#frag",
        "https://ai.api.cloud.yandex.net/v1@evil.example",
        "https://[2606:4700::6810:7b5f]:443/v1",
    ],
)
def test_deploy_reads_the_model_host_exactly_as_the_service_does(url: str):
    script = (ROOT / "scripts" / "deploy_stand.sh").read_text(encoding="utf-8")
    start = script.index("url_host() {")
    function = script[start : script.index("\n}\n", start) + 3]
    out = subprocess.run(["bash", "-c", function + 'url_host "$1"', "bash", url], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == (urlparse(url).hostname or "").lower()


@pytest.mark.skipif(os.name == "nt", reason="выкладка стенда — bash и python3 на сервере Linux")
@pytest.mark.parametrize(
    "url", ["http://openrouter.ai/api/v1", "https://user@evil.example@openrouter.ai/v1", "https://", "openrouter.ai"]
)
def test_deploy_refuses_urls_the_service_would_not_take(url: str):
    script = (ROOT / "scripts" / "deploy_stand.sh").read_text(encoding="utf-8")
    start = script.index("url_host() {")
    function = script[start : script.index("\n}\n", start) + 3]
    out = subprocess.run(["bash", "-c", function + 'url_host "$1"', "bash", url], capture_output=True, text=True)
    assert out.returncode != 0 and out.stdout == ""
