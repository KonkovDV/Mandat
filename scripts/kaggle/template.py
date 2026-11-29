"""Ноутбук Kaggle: замер консультанта «Мандата» на модели в контуре — Ollama на видеокарте этой же машины.

Сценарий собирает ``scripts/kaggle/build.py``: подставляет упакованный проект, модель, предел вызова и отпечаток весов.
Шаги: распаковка, зависимости ядра (Python 3.11+, defusedxml и cryptography тех версий и с теми хешами, что
в ``requirements/runtime.lock``), установка Ollama закреплённой версии официальным установщиком, загрузка модели,
сверка отпечатка весов, прогрев, затем ``scripts/eval_advisory.py`` против Ollama на 127.0.0.1 с окружением
из ``scripts/kaggle/eval.env``. К модели обращается только замер, через ``eval_complete``; сам сценарий запускает
команды установки и ``ollama``.
Итог — в /kaggle/working/out: summary.json (сводка замера v2 с порогами приёмки, версией Ollama и отпечатком весов),
eval.json (по вызовам), table.md, ollama.log.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

PAYLOAD = "@@PAYLOAD@@"
MODEL = "@@MODEL@@"
# Отпечаток файла весов (sha256:…), с которым сверяется загрузка; пусто — сверки нет, отпечаток только записывается.
WEIGHTS_DIGEST = "@@DIGEST@@"
WORKERS, TIMEOUT = 2, int("@@TIMEOUT@@")
# Версия Ollama замеров v2 (docs/eval/onprem-v2-*.json); официальный установщик ставит именно её.
OLLAMA_VERSION = "0.40.19"
# Зависимости ядра, которые нужны замеру: версии и хеши — из requirements/runtime.lock.
EVAL_PACKAGES = ("defusedxml", "cryptography", "cffi", "pycparser")
WORK = Path("/kaggle/working")
OUT, PROJECT = WORK / "out", WORK / "mandat"
T0 = time.monotonic()


def sh(cmd: str, *, check: bool = True, env: dict[str, str] | None = None) -> str:
    print(f"\n[{time.monotonic() - T0:6.0f} с] $ {cmd}", flush=True)
    r = subprocess.run(cmd, shell=True, text=True, capture_output=True, env=env, cwd=PROJECT)  # noqa: S602
    print(r.stdout[-4000:], r.stderr[-2000:], flush=True)
    if check and r.returncode:
        raise SystemExit(f"не удалось: {cmd}")
    return r.stdout


def timed(cmd: str, **kw: object) -> tuple[str, float]:
    t = time.monotonic()
    out = sh(cmd, **kw)  # type: ignore[arg-type]
    return out, round(time.monotonic() - t, 1)


def env_file(path: Path) -> dict[str, str]:
    rows = [x.split("=", 1) for x in path.read_text("utf-8").splitlines() if "=" in x and not x.startswith("#")]
    return {k.strip(): v.strip() for k, v in rows}


def eval_lock(lock: Path, target: Path) -> Path:
    """Выписка из lock-файла: только пакеты замера, с их версиями, маркерами и хешами — для ``--require-hashes``."""
    blocks = re.split(r"\n(?=\S)", lock.read_text("utf-8"))
    keep = [b for b in blocks if (m := re.match(r"([A-Za-z0-9_.-]+)==", b)) and m.group(1).lower() in EVAL_PACKAGES]
    found = {re.match(r"([A-Za-z0-9_.-]+)==", b).group(1).lower() for b in keep}  # type: ignore[union-attr]
    if found != set(EVAL_PACKAGES):
        raise SystemExit(f"в {lock.name} нет пакетов замера: {sorted(set(EVAL_PACKAGES) - found)}")
    target.write_text("\n".join(b.rstrip() for b in keep) + "\n", "utf-8")
    return target


def python() -> str:
    """Интерпретатор для ядра: свой, если он 3.11+, иначе 3.11 через uv. Зависимости — строго по хешам lock-файла."""
    lock = eval_lock(PROJECT / "requirements" / "runtime.lock", WORK / "eval.lock")
    if sys.version_info >= (3, 11):  # noqa: UP036 — Python ноутбука может быть старше, чем нужен ядру
        sh(f"{sys.executable} -m pip install -q --require-hashes -r {lock}")
        return sys.executable
    sh("pip install -q uv==0.11.32 && uv venv -q -p 3.11 /kaggle/py311")  # та же версия uv, что собирала lock-файлы
    sh(f"uv pip install -q -p /kaggle/py311/bin/python --require-hashes -r {lock}")
    return "/kaggle/py311/bin/python"


def weights_digest(modelfile: str) -> str | None:
    """Отпечаток файла весов из ``ollama show --modelfile``: строка ``FROM …/blobs/sha256-<hex>``."""
    m = re.search(r"^FROM\s+\S*sha256[-:]([0-9a-f]{64})\s*$", modelfile, re.M)
    return f"sha256:{m.group(1)}" if m else None


def model_id(listing: str) -> str | None:
    """Идентификатор модели в Ollama (12 знаков) из ``ollama list``."""
    for line in listing.splitlines():
        cells = line.split()
        if len(cells) >= 2 and cells[0] == MODEL:
            return cells[1]
    return None


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(PAYLOAD)), mode="r:gz") as tar:
        tar.extractall(WORK, filter="data")
    gpu = sh("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader", check=False).strip()
    py = python()
    sh("apt-get -qq update > /dev/null && apt-get -qq install -y zstd > /dev/null", check=False)  # нужен установщику
    sh(f"curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION={OLLAMA_VERSION} sh")
    version = sh("ollama --version", check=False).strip().split()[-1:]
    if version != [OLLAMA_VERSION]:
        raise SystemExit(f"установлена Ollama {version}, а замер закреплён на {OLLAMA_VERSION}")
    server_env = dict(os.environ, OLLAMA_CONTEXT_LENGTH="8192", OLLAMA_KEEP_ALIVE="2h")
    server_env["OLLAMA_NUM_PARALLEL"] = str(WORKERS)
    with (OUT / "ollama.log").open("w") as log:
        server = subprocess.Popen(["ollama", "serve"], stdout=log, stderr=subprocess.STDOUT, env=server_env)  # noqa: S607
        for _ in range(120):
            if subprocess.run(["ollama", "list"], capture_output=True).returncode == 0:  # noqa: S607
                break
            time.sleep(1)
        _, pull_s = timed(f"ollama pull {MODEL}")
        digest = weights_digest(sh(f"ollama show --modelfile {MODEL}", check=False))
        ident = model_id(sh("ollama list", check=False))
        if WEIGHTS_DIGEST and digest != WEIGHTS_DIGEST:
            raise SystemExit(f"веса {MODEL}: отпечаток {digest}, а замер закреплён на {WEIGHTS_DIGEST}")
        _, warm_s = timed(f"ollama run {MODEL} 'Ответь одним словом: готов'")
        env = dict(os.environ, PYTHONPATH="src", **env_file(PROJECT / "scripts/kaggle/eval.env"))
        cmd = f"{py} scripts/eval_advisory.py --models {MODEL} --workers {WORKERS} --timeout {TIMEOUT}"
        started = time.time()
        table, eval_s = timed(f"{cmd} --out {OUT}/eval.json", env=env)
        ps = sh("ollama ps", check=False).strip().splitlines()
        server.terminate()
    (OUT / "table.md").write_text(table, "utf-8")
    result = json.loads((OUT / "eval.json").read_text("utf-8"))[0]
    rows = result["details"]["charter"]
    repo, _, quant = MODEL.removeprefix("hf.co/").partition(":")
    summary = {
        "model": repo.removesuffix("-GGUF"),
        "weights": MODEL,
        "quantization": quant,
        "server": f"Ollama {' '.join(version)}".strip(),
        "ollama_version": OLLAMA_VERSION,
        "ollama_model_id": ident,
        "weights_blob": digest,
        "gpu": gpu,
        # Дата по Москве, как в docs/eval; время начала замера — UTC.
        "date": time.strftime("%Y-%m-%d", time.gmtime(started + 3 * 3600)),
        "time_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(started)),
        "set": "v2",
        "charter": result["charter"],
        "explain": result["explain"],
        "median_s": result["median_s"],
        "p95_s": result["p95_s"],
        "calls": result["calls"],
        "acceptance": result["acceptance"],
        "false_fact_rows": [x["id"] for x in rows if x["fp"]],
        "missed_rows": [x["id"] for x in rows if x["fn"]],
        "error_rows": [x["id"] for x in rows if not x["ok"]],
        "workers": WORKERS,
        "timeout_s": TIMEOUT,
        "seconds": {"pull": pull_s, "warmup": warm_s, "benchmark": eval_s},
        "ollama_ps": ps,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1), flush=True)
    shutil.rmtree(PROJECT, ignore_errors=True)  # в выводе ноутбука — только out/


if __name__ == "__main__":
    main()
