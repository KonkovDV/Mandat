"""Выкладка стенда (``scripts/deploy_stand.sh``): релизы с откатом, ограничения systemd по одному, сторож через nginx,
зашифрованные копии с проверкой восстановления.

Находки U-18, U-19, U-40 и U-43 аудита. Функции и вложенные скрипты берутся из самого ``deploy_stand.sh`` и
запускаются в bash с заглушками systemctl, curl и nginx: на машине разработчика нет systemd и root.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ROOT

from mandat.api.app import build_stamp
from mandat.audit import journal
from mandat.services import backup as backups

pytestmark = pytest.mark.skipif(os.name == "nt", reason="выкладка стенда — bash на сервере Linux")

SCRIPT = ROOT / "scripts" / "deploy_stand.sh"
SECRET = "0123456789abcdef0123456789abcdef01234567"


def _text() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _function(*names: str) -> str:
    text = _text()
    out = []
    for name in names:
        start = text.index(f"\n{name}() {{") + 1
        out.append(text[start : text.index("\n}\n", start) + 3])
    return "".join(out)


def _heredoc(opener: str, terminator: str) -> str:
    text = _text()
    start = text.index(opener)
    body = text[text.index("\n", start) + 1 :]
    return body[: body.index(f"\n{terminator}\n") + 1]


def _bash(code: str, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "-c", code, "bash", *args], capture_output=True, text=True, env=env, timeout=120)


def _executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


# --- U-40: блокировка, BUILD, файл настроек, релизы, откат, HTTPS -------------------------------------------------


def test_one_deploy_at_a_time():
    text = _text()
    lock = text.index('exec 9>"$LOCK"')
    assert text.index('flock -n 9 || die "уже идёт другая выкладка или откат', lock) < text.index('log "Пакеты"')
    assert lock < text.index('if [ "$ACTION" = rollback ]; then') and "LOCK=/run/lock/mandat-stand-deploy.lock" in text


def test_release_name_marks_uncommitted_changes_dirty(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "notes.txt").write_text("заметки\n", encoding="utf-8")
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    git = ["git", "-C", str(repo), *who]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    code = _function("release_id") + 'SRC="$1"; release_id'
    env = {k: v for k, v in os.environ.items() if k != "MANDAT_COMMIT"}
    clean = _bash(code, str(repo), env=env).stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{40}", clean)
    (repo / "notes.txt").write_text("правка вне выкладки\n", encoding="utf-8")
    assert _bash(code, str(repo), env=env).stdout.strip() == clean
    (repo / "src" / "new.py").write_text("", encoding="utf-8")
    assert _bash(code, str(repo), env=env).stdout.strip() == clean + "-dirty"
    (repo / "src" / "new.py").unlink()
    (repo / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert _bash(code, str(repo), env=env).stdout.strip() == clean + "-dirty"
    assert _bash(code, str(tmp_path), env=env).stdout.strip() == "local"
    assert _bash(code, str(repo), env={**env, "MANDAT_COMMIT": "ABCDEF1"}).stdout.strip() == "abcdef1"


def test_health_shows_a_dirty_build(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MANDAT_COMMIT", raising=False)
    full = "0123456789abcdef0123456789abcdef01234567-dirty"
    for stamp, seen in ((full, full), ("15B52E9-dirty", "15b52e9-dirty"), ("15b52e9-dirtyx", None), ("-dirty", None)):
        (tmp_path / "BUILD").write_text(stamp + "\n", encoding="utf-8")
        assert build_stamp() == seen


def test_settings_update_replaces_only_managed_lines(tmp_path):
    env = tmp_path / "mandat-stand.env"
    env.write_text(
        "MANDAT_STAND=1\nMANDAT_LLM_BASE_URL=https://openrouter.ai/api/v1\nMANDAT_LLM_BREAKER_FAILURES=5\n"
        "MANDAT_LLM_CACHE_ENTRIES=0\nMANDAT_LLM_ALLOW_PRIVATE_NETWORK=1\n",
        encoding="utf-8",
    )
    env.chmod(0o600)
    code = _function("env_set", "env_unset") + (
        'ENV_FILE="$1"; env_set MANDAT_LLM_BASE_URL https://ai.api.cloud.yandex.net/v1; '
        "env_set MANDAT_LLM_EXTRA \"'{}'\"; env_unset MANDAT_LLM_CACHE_ENTRIES"
    )
    assert _bash(code, str(env)).returncode == 0
    lines = env.read_text(encoding="utf-8").splitlines()
    assert sorted(lines) == sorted(
        [
            "MANDAT_STAND=1",
            "MANDAT_LLM_BREAKER_FAILURES=5",
            "MANDAT_LLM_ALLOW_PRIVATE_NETWORK=1",
            "MANDAT_LLM_BASE_URL=https://ai.api.cloud.yandex.net/v1",
            "MANDAT_LLM_EXTRA='{}'",
        ]
    )
    assert stat.S_IMODE(env.stat().st_mode) == 0o600 and not list(tmp_path.glob("mandat-stand.env.*"))
    text = _text()
    assert "sed -i '/^MANDAT_LLM_/d'" not in text
    off = text[text.index('if [ "$LLM_KEY" = off ]; then') :]
    assert off.index(
        "for key in MANDAT_LLM_BASE_URL MANDAT_LLM_MODEL MANDAT_LLM_API_KEY MANDAT_LLM_ALLOWED_HOSTS MANDAT_LLM_EXTRA"
    ) < off.index("env_set MANDAT_LLM_BASE_URL")


def _releases(tmp_path: Path, names: list[str], current: str) -> tuple[Path, Path]:
    releases = tmp_path / "releases"
    for age, name in enumerate(names):
        folder = releases / name
        folder.mkdir(parents=True)
        if not name.startswith("broken"):
            (folder / ".complete").touch()
        os.utime(folder, (1_000_000 + age, 1_000_000 + age))
    link = tmp_path / "current"
    link.symlink_to(releases / current)
    return releases, link


def test_releases_keep_three_and_never_the_running_one(tmp_path):
    releases, link = _releases(tmp_path, ["a1", "b2", "c3", "d4", "e5", "broken6"], current="a1")
    functions = _function("releases_by_age", "current_release", "previous_release", "prune_releases")
    code = functions + 'RELEASES="$1" CURRENT="$2" KEEP_RELEASES=3; previous_release; prune_releases'
    out = _bash(code, str(releases), str(link))
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "e5", "без аргумента откат берёт самый свежий собранный релиз, кроме работающего"
    assert sorted(p.name for p in releases.iterdir()) == ["a1", "d4", "e5"]


def test_rollback_is_one_command_and_switches_the_link(tmp_path):
    text = _text()
    assert "rollback) ACTION=rollback; TARGET=${2:-} ;;" in text and "releases) ACTION=releases ;;" in text
    block = text[text.index('if [ "$ACTION" = rollback ]; then') : text.index('log "Пакеты"')]
    releases, link = _releases(tmp_path, ["old", "new"], current="new")
    harness = (
        "set -euo pipefail\n"
        'RELEASES="$1" CURRENT="$2" TARGET="${3:-}" ACTION=rollback\n'
        'log() { :; }; die() { echo "die: $*" >&2; exit 1; }; self_check() { :; }\n'
        'start_ok() { [ "$(basename "$(readlink -f "$CURRENT")")" != "${BROKEN:-none}" ]; }\n'
        + _function("releases_by_age", "current_release", "previous_release", "link_release")
        + block
    )
    out = _bash(harness, str(releases), str(link))
    assert out.returncode == 0, out.stderr
    assert os.readlink(link) == str(releases / "old") and "rollback new" in out.stdout
    out = _bash(harness, str(releases), str(link), "new", env={**os.environ, "BROKEN": "new"})
    assert out.returncode == 1 and "возвращён old" in out.stderr and os.readlink(link) == str(releases / "old")
    assert _bash(harness, str(releases), str(link), "../..").returncode != 0


def _switch_harness(tmp_path: Path) -> tuple[str, Path]:
    text = _text()
    block = text[text.index('log "Переключение на релиз $RELEASE_NAME"') : text.index('log "Ограничения systemd')]
    root = tmp_path / "vm"
    for name in ("old", "new"):
        (root / "releases" / name).mkdir(parents=True)
    (root / "current").symlink_to(root / "releases" / "old")
    (root / "saved").mkdir()
    for name, before, after in (("unit", "old-unit", "new-unit"), ("env", "OLD=1", "NEW=1"), ("hardening", "h1", "h2")):
        (root / "saved" / name).write_text(before, encoding="utf-8")
        (root / name).write_text(after, encoding="utf-8")
    harness = (
        "set -euo pipefail\n"
        'R="$1"; RELEASES=$R/releases CURRENT=$R/current ENV_FILE=$R/env UNIT=$R/unit HARDENING=$R/hardening\n'
        "SAVED=$R/saved RELEASE_NAME=new PREV_LINK=$R/releases/old\n"
        'log() { :; }; warn() { echo "warn: $*" >&2; }; die() { echo "die: $*" >&2; exit 1; }; systemctl() { :; }\n'
        'start_ok() { case "${STARTS:-old}" in old) [ "$(readlink "$CURRENT")" = "$RELEASES/old" ] '
        '&& [ "$(cat "$UNIT")" = old-unit ] ;; bare) [ ! -f "$HARDENING" ] ;; esac; }\n'
        + _function("link_release")
        + block
    )
    return harness, root


def test_release_that_does_not_start_gives_the_stand_back(tmp_path):
    harness, root = _switch_harness(tmp_path)
    out = _bash(harness, str(root))
    assert out.returncode == 1 and "работает прежний" in out.stderr
    assert os.readlink(root / "current") == str(root / "releases" / "old")
    assert [(root / n).read_text(encoding="utf-8") for n in ("unit", "env", "hardening")] == ["old-unit", "OLD=1", "h1"]


def test_release_that_needs_fewer_restrictions_starts_without_them(tmp_path):
    harness, root = _switch_harness(tmp_path)
    out = _bash(harness, str(root), env={**os.environ, "STARTS": "bare"})
    assert out.returncode == 0, out.stderr
    assert os.readlink(root / "current") == str(root / "releases" / "new") and not (root / "hardening").exists()
    assert "пробую без них" in out.stderr


def test_https_that_was_asked_for_and_not_issued_fails_the_deploy_but_keeps_the_stand():
    text = _text()
    failed = text[text.index("elif certbot --nginx") :]
    branch = failed[failed.index("else\n") : failed.index("\nfi\n")]
    assert "HTTPS_MISSING=1" in branch and "cookie 0" in branch, "стенд остаётся работать по HTTP"
    tail = text.rstrip().splitlines()[-5:]
    assert tail[0] == 'if [ "$HTTPS_MISSING" = 1 ]; then' and tail[-1] == "fi" and "die " in "\n".join(tail)
    assert 'case "$HTTPS" in 0|1) ;;' in text and 'elif [ "$HTTPS" = 0 ]; then' in text


# --- U-18: ограничения systemd по одному -------------------------------------------------------------------------


def _harden(tmp_path: Path, refuse: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    drop = tmp_path / "hardening.conf"
    code = _function("harden_conf", "harden_name", "harden") + (
        'HARDENING="$1"; REFUSE="$2"\n'
        'warn() { echo "warn: $*" >&2; }; die() { echo "die: $*" >&2; exit 1; }\n'
        'start_ok() { echo start >> "$HARDENING.starts"; [ -z "$REFUSE" ] || ! grep -qF -- "$REFUSE" "$HARDENING"; }\n'
        "harden\n"
    )
    return _bash(code, str(drop), refuse), drop


def _conf(*groups: str) -> str:
    return _bash(_function("harden_conf") + 'harden_conf "$@"', *groups).stdout


@pytest.mark.parametrize(
    ("refuse", "kept", "starts"),
    [
        ("", ("af", "sys", "deny"), 3),
        ("~@privileged", ("af", "sys"), 4),
        ("=@system-service", ("af",), 3),
        ("RestrictAddressFamilies", ("sys", "deny"), 3),
    ],
)
def test_each_restriction_is_kept_only_if_the_service_starts_with_it(tmp_path, refuse, kept, starts):
    out, drop = _harden(tmp_path, refuse)
    assert out.returncode == 0, out.stderr
    assert drop.read_text(encoding="utf-8") == _conf(*kept)
    assert len((tmp_path / "hardening.conf.starts").read_text().splitlines()) == starts
    if refuse:
        assert "не стартует, снято" in out.stderr


def test_full_restrictions_from_the_last_deploy_are_not_retested(tmp_path):
    drop = tmp_path / "hardening.conf"
    drop.write_text(_conf("af", "sys", "deny"), encoding="utf-8")
    out, _ = _harden(tmp_path, "")
    assert out.returncode == 0 and not (tmp_path / "hardening.conf.starts").exists()


def test_restriction_set_matches_the_audit():
    conf = _conf("af", "sys", "deny").splitlines()
    assert conf[1:] == [
        "[Service]",
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6",
        "SystemCallArchitectures=native",
        "SystemCallFilter=@system-service",
        "SystemCallErrorNumber=EPERM",
        "SystemCallFilter=~@privileged @resources",
    ]
    unit = _heredoc('cat > "$UNIT" <<UNIT', "UNIT")
    assert "WorkingDirectory=$CURRENT" in unit and "ExecStart=$CURRENT/.venv/bin/mandat serve" in unit


# --- U-43: сторож через nginx, перезапуск nginx --------------------------------------------------------------------


class Watchdog:
    def __init__(self, tmp_path: Path) -> None:
        self.dir = tmp_path
        self.script = _executable(tmp_path / "watchdog", _heredoc("cat > \"$WATCHDOG\" <<'SH'", "SH"))
        stubs = tmp_path / "bin"
        stubs.mkdir()
        _executable(
            stubs / "systemctl",
            '#!/usr/bin/env bash\nif [ "$1" = is-active ]; then cat "$STUB/state"; exit 0; fi\n'
            'echo "$*" >> "$STUB/calls"\n',
        )
        _executable(
            stubs / "curl",
            '#!/usr/bin/env bash\nprintf \'%s\\n\' "$*" >> "$STUB/argv"\n'
            'case "$*" in *@-*) cat >> "$STUB/stdin" ;; esac\n'
            'case "$*" in *127.0.0.1:8000*) exit "$(cat "$STUB/direct")" ;; *) exit "$(cat "$STUB/nginx")" ;; esac\n',
        )
        _executable(stubs / "nginx", "#!/usr/bin/env bash\nexit 0\n")
        (tmp_path / "run").mkdir()
        self.env = {
            **os.environ,
            "PATH": f"{stubs}:{os.environ['PATH']}",
            "STUB": str(tmp_path),
            "RUNTIME_DIRECTORY": str(tmp_path / "run"),
            "MANDAT_STAND_DEPLOY_LOCK": str(tmp_path / "deploy.lock"),
            "MANDAT_STAND_PORT": "8000",
            "MANDAT_STAND_DOMAIN": "stand.example",
            "MANDAT_STAND_GATEWAY_SECRET": SECRET,
        }
        self.set(state="active", direct=0, nginx=0)

    def set(self, **files: object) -> None:
        for name, value in files.items():
            (self.dir / name).write_text(f"{value}\n", encoding="utf-8")

    def run(self, mode: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(self.script), mode], capture_output=True, text=True, env=self.env)

    def calls(self) -> list[str]:
        path = self.dir / "calls"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def test_watchdog_counts_nginx_failures_and_never_puts_the_secret_in_arguments(tmp_path):
    dog = Watchdog(tmp_path)
    assert dog.run("check").returncode == 0 and dog.calls() == []
    dog.set(nginx=7)
    results = [dog.run("check") for _ in range(3)]
    assert [r.returncode for r in results] == [0, 0, 1] and "(nginx)" in results[-1].stdout
    argv = (tmp_path / "argv").read_text(encoding="utf-8")
    assert SECRET not in argv and "Host: stand.example" in argv and "http://127.0.0.1/health" in argv
    assert (tmp_path / "stdin").read_text(encoding="utf-8").splitlines()[0] == f"X-Mandat-Gateway: {SECRET}"
    dog.env["MANDAT_STAND_WATCHDOG_TLS"] = "1"
    dog.run("check")
    assert "--resolve stand.example:443:127.0.0.1 https://stand.example/health" in (tmp_path / "argv").read_text()


def test_watchdog_repair_restarts_what_does_not_answer(tmp_path):
    dog = Watchdog(tmp_path)
    dog.set(nginx=7)
    assert dog.run("repair").returncode == 0 and dog.calls() == ["reset-failed nginx", "restart nginx"]
    (tmp_path / "calls").unlink()
    dog.set(nginx=22)
    out = dog.run("repair")
    assert out.returncode == 1 and "нужен оператор" in out.stdout and dog.calls() == []
    dog.set(direct=7, nginx=0)
    assert dog.run("repair").returncode == 0 and dog.calls() == ["reset-failed mandat-stand", "restart mandat-stand"]
    (tmp_path / "calls").unlink()
    dog.set(state="inactive")
    assert dog.run("check").returncode == 0 and dog.run("repair").returncode == 0 and dog.calls() == []
    assert dog.run("probe").returncode == 1, "выкладка видит, что служба остановлена"


def test_watchdog_waits_while_a_deploy_holds_the_lock(tmp_path):
    import fcntl  # только POSIX: на Windows модуль пропущен целиком

    dog = Watchdog(tmp_path)
    dog.set(direct=7)
    with (tmp_path / "deploy.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for _ in range(4):
            out = dog.run("check")
            assert out.returncode == 0 and "идёт выкладка" in out.stdout
        assert dog.run("probe").returncode == 1, "проверка выкладки блокировку не ждёт"
    assert not (tmp_path / "argv").exists() or (tmp_path / "argv").read_text().count("8000") <= 1


def test_watchdog_units_run_the_check_unprivileged_and_nginx_restarts_itself():
    service = _heredoc("cat > /etc/systemd/system/mandat-stand-watchdog.service <<UNIT", "UNIT")
    assert "User=mandat" in service and "OnFailure=mandat-stand-watchdog-repair.service" in service
    assert "EnvironmentFile=-$WATCHDOG_ENV" in service and "ExecStart=$WATCHDOG check" in service
    assert "EnvironmentFile=$ENV_FILE" not in service, "у сторожа нет ключа модели и ключа ПДн"
    repair = _heredoc("cat > /etc/systemd/system/mandat-stand-watchdog-repair.service <<UNIT", "UNIT")
    assert "User=" not in repair and "ExecStart=$WATCHDOG repair" in repair
    nginx = _heredoc("cat > /etc/systemd/system/nginx.service.d/mandat-stand.conf <<'UNIT'", "UNIT")
    assert "Restart=on-failure" in nginx and "RestartSec=5s" in nginx
    text = _text()
    block = text[text.index("(umask 077 && {\n  printf 'MANDAT_STAND_PORT=") :]
    block = block[: block.index('chmod 600 "$WATCHDOG_ENV"')]
    assert '} > "$WATCHDOG_ENV")' in block and "MANDAT_STAND_GATEWAY_SECRET=%s" in block


# --- U-19: копии в age, проверка восстановления ------------------------------------------------------------------


@pytest.fixture
def vm(tmp_path):
    """Каталоги стенда, mandat из этого окружения и скрипт копий из deploy_stand.sh."""
    if shutil.which("age") is None or shutil.which("age-keygen") is None:
        pytest.skip("нет age")
    data = tmp_path / "state"
    data.mkdir()
    for n in range(3):
        journal.append(data / "journal.jsonl", action="verify", actor="stand", role="operator", case_id=f"c-{n}")
    (data / "conclusions").mkdir()
    (data / "conclusions" / "c-1.json").write_text('{"case_id": "c-1"}', encoding="utf-8")
    bin_dir = tmp_path / "app" / "current" / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    _executable(
        bin_dir / "mandat",
        f'#!/usr/bin/env bash\nexec "{sys.executable}" -c "import sys; from mandat.cli import main; '
        'sys.exit(main(sys.argv[1:]))" "$@"\n',
    )
    script = _executable(tmp_path / "mandat-stand-backup", _heredoc("cat > \"$BACKUP_BIN\" <<'SH'", "SH"))
    key = tmp_path / "operator" / "backup.key"  # ключ оператора — у оператора, не в каталогах стенда
    key.parent.mkdir()
    subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
    public = subprocess.run(["age-keygen", "-y", str(key)], check=True, capture_output=True, text=True).stdout.strip()
    hook = _executable(tmp_path / "upload", f'#!/usr/bin/env bash\necho "$1" >> "{tmp_path}/uploaded"\n')
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "MANDAT_STAND_APP": str(tmp_path / "app"),
        "MANDAT_STAND_DIR": str(data),
        "MANDAT_STAND_BACKUPS": str(tmp_path / "backups"),
        "TMPDIR": str(tmp_path),
    }
    (tmp_path / "backups").mkdir(mode=0o700)
    return {"tmp": tmp_path, "script": script, "env": env, "key": key, "public": public, "hook": hook}


def _run(vm, mode: str, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(vm["script"]), mode], capture_output=True, text=True, env={**vm["env"], **extra}, timeout=120
    )


def test_daily_copy_is_encrypted_for_the_operator_and_only_the_sealed_copy_is_uploaded(vm):
    out_dir = vm["tmp"] / "backups"
    assert _run(vm, "daily").returncode == 0, "без ключа age — открытая копия, как раньше"
    [plain] = [p for p in out_dir.iterdir() if backups.NAME.fullmatch(p.name)]
    sealed = _run(
        vm, "daily", MANDAT_STAND_BACKUP_AGE_RECIPIENT=vm["public"], MANDAT_STAND_BACKUP_UPLOAD=str(vm["hook"])
    )
    assert sealed.returncode == 0, sealed.stderr
    names = sorted(p.name for p in out_dir.iterdir())
    assert len(names) == 2 and all(n.endswith(".tar.age") for n in names), "открытых копий не остаётся"
    assert plain.name + ".tar.age" in names or any(n.startswith(plain.name) for n in names)
    uploaded = (vm["tmp"] / "uploaded").read_text(encoding="utf-8").splitlines()
    assert len(uploaded) == 1 and uploaded[0].endswith(".tar.age") and Path(uploaded[0]).exists()
    assert (out_dir / Path(uploaded[0]).name).read_bytes().startswith(b"age-encryption.org/v1")
    # Восстановление у оператора: его ключ расшифровывает копию, и она проходит проверку.
    restored = vm["tmp"] / "restored"
    restored.mkdir()
    decrypt = subprocess.run(["age", "-d", "-i", str(vm["key"]), uploaded[0]], check=True, capture_output=True)
    subprocess.run(["tar", "-C", str(restored), "-xf", "-"], input=decrypt.stdout, check=True)
    [copy] = list(restored.iterdir())
    assert backups.verify_copy(copy) == []


def test_weekly_restore_check_plain_and_encrypted(vm):
    out_dir = vm["tmp"] / "backups"
    assert _run(vm, "restore-check").returncode == 1, "копий ещё нет"
    assert _run(vm, "daily").returncode == 0
    check = _run(vm, "restore-check")
    assert check.returncode == 0 and json.loads(check.stdout)["ok"] is True, check.stderr
    [plain] = list(out_dir.iterdir())
    (plain / "data" / "conclusions" / "c-1.json").write_text('{"case_id": "x"}', encoding="utf-8")
    assert _run(vm, "restore-check").returncode == 1, "испорченная копия не проходит проверку"
    sealed = {"MANDAT_STAND_BACKUP_AGE_RECIPIENT": vm["public"]}
    assert _run(vm, "daily", **sealed).returncode == 0
    check = _run(vm, "restore-check", **sealed)
    assert check.returncode == 0 and json.loads(check.stdout)["ok"] is True, check.stderr
    newest = max(out_dir.iterdir(), key=lambda p: p.name)
    newest.write_bytes(b"not an age file")
    bad = _run(vm, "restore-check", **sealed)
    assert bad.returncode == 1 and "не файл age" in bad.stderr
    old = 1_000_000_000
    newest.write_bytes(b"age-encryption.org/v1\n")
    os.utime(newest, (old, old))
    assert "старше двух суток" in _run(vm, "restore-check", **sealed).stderr
    assert not list(vm["tmp"].glob("tmp.*")), "временные каталоги проверки удалены"


def test_backup_units_and_settings():
    text = _text()
    assert "OnCalendar=Sun *-*-* 04:40:00 Europe/Moscow" in text and "ExecStart=$BACKUP_BIN $run" in text
    assert "systemctl start mandat-stand-restore-check.service" in text
    assert '[[ "$key" =~ ^age1[0-9a-z]{58}$ ]]' in text and "apt-get install -y -qq age" in text
    assert "MANDAT_STAND_BACKUP_UPLOAD работает только с MANDAT_STAND_BACKUP_AGE_RECIPIENT" in text


def test_failed_first_nginx_config_restores_the_site_links(tmp_path):
    """Первая выкладка без прежнего сайта: после отказа nginx -t ссылка на снятый сайт не остаётся, default возвращается
    (прогон выкладки нашёл nginx, который после такого возврата не проходил nginx -t)."""
    text = _text()
    block = text[text.index("NGINX_SAVED=$(mktemp -d)") : text.index('mkdir -p "$BANNED_DIR"\ncat > "$LIMITS_CONF"')]
    enabled = tmp_path / "enabled"
    enabled.mkdir()
    (enabled / "default").symlink_to("/etc/nginx/sites-available/default")
    harness = (
        "set -euo pipefail\n"
        f"LIMITS_CONF={tmp_path}/limits.conf GATEWAY_CONF={tmp_path}/gateway.conf SITE={tmp_path}/site\n"
        + block.replace("/etc/nginx/sites-enabled", str(enabled))
        + f'echo new > "$SITE"; ln -sf "$SITE" {enabled}/mandat-stand; rm -f {enabled}/default\n'
        + "nginx_restore\n"
    )
    out = _bash(harness)
    assert out.returncode == 0, out.stderr
    assert sorted(p.name for p in enabled.iterdir()) == ["default"] and not (tmp_path / "site").exists()
    assert os.readlink(enabled / "default") == "/etc/nginx/sites-available/default"
