"""Собрать приватный ноутбук Kaggle: замер консультанта на модели в контуре (Ollama на видеокарте T4).

    python scripts/kaggle/build.py --user <аккаунт Kaggle>                       # T-lite-it-2.1, предел вызова 120 с
    python scripts/kaggle/build.py --user <аккаунт Kaggle> --model hf.co/t-tech/T-pro-it-2.1-GGUF:Q4_K_M --timeout 300
    kaggle kernels push -p var/kaggle
    kaggle kernels status <аккаунт>/mandat-onprem-eval
    kaggle kernels output <аккаунт>/mandat-onprem-eval -p var/kaggle_out

В сценарий ноутбука упаковываются пакет ``src/mandat``, замер ``scripts/eval_advisory.py`` с его наборами
(``examples/advisory``, ``examples/cases``), ``pyproject.toml``, ``requirements/runtime.lock`` (зависимости ставятся
по его хешам) и окружение прогона ``scripts/kaggle/eval.env``. Загруженные веса сверяются с отпечатком: по умолчанию —
отпечаток прогона v2 этой модели (``docs/eval/onprem-v2-*.json``), другой задаёт ``--weights-digest``.
Данные синтетические; ноутбук приватный, с T4 и интернетом (установка Ollama, загрузка модели). Итог прогона —
``out/summary.json`` в выводе ноутбука, он кладётся в ``docs/eval/``. Ключ Kaggle в файлы не пишется.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PARTS = (
    "src/mandat",
    "scripts/eval_advisory.py",
    "scripts/kaggle/eval.env",
    "examples/advisory",
    "examples/cases",
    "pyproject.toml",
    "requirements/runtime.lock",
)
MODEL = "hf.co/t-tech/T-lite-it-2.1-GGUF:Q4_K_M"
# Отпечатки файлов весов замеров v2 (docs/eval/onprem-v2-*.json): повторный замер идёт на тех же весах или падает.
WEIGHTS = {
    "hf.co/t-tech/T-lite-it-2.1-GGUF:Q4_K_M": "sha256:68c75f5940c36baca18113058ad3d55f6d1d3e1123a8053bb4bba8481805c960",
    "hf.co/t-tech/T-pro-it-2.1-GGUF:Q4_K_M": "sha256:b19e88cc1154b4b0c99f09bc7b57b8e5f3a6af4135581a3bfd31a2518ed58714",
}
SLUG = "mandat-onprem-eval"


def payload() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for part in PARTS:
            path = ROOT / part
            for f in sorted([path] if path.is_file() else path.rglob("*")):
                if f.is_file() and "__pycache__" not in f.parts:
                    tar.add(f, arcname=f"mandat/{f.relative_to(ROOT).as_posix()}")
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True, help="аккаунт Kaggle, владелец ноутбука")
    ap.add_argument("--model", default=MODEL, help="модель Ollama (hf.co/<репозиторий GGUF>:<квантование>)")
    ap.add_argument("--timeout", type=int, default=120, help="предел вызова модели, с (T-pro-it-2.1 на T4 — 300)")
    ap.add_argument("--weights-digest", help="sha256:<hex> файла весов; по умолчанию — из замера v2 этой модели")
    ap.add_argument("--out", default=str(ROOT / "var" / "kaggle"))
    args = ap.parse_args()
    template = (Path(__file__).parent / "template.py").read_text("utf-8")
    digest = args.weights_digest or WEIGHTS.get(args.model, "")
    code = (
        template.replace("@@PAYLOAD@@", base64.b64encode(payload()).decode())
        .replace("@@MODEL@@", args.model)
        .replace("@@DIGEST@@", digest)
        .replace("@@TIMEOUT@@", str(args.timeout))
    )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{SLUG}.py").write_text(code, "utf-8")
    meta = {
        "id": f"{args.user}/{SLUG}",
        "title": SLUG,
        "code_file": f"{SLUG}.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [],
        "kernel_sources": [],
        "competition_sources": [],
        "model_sources": [],
    }
    (out / "kernel-metadata.json").write_text(json.dumps(meta, indent=1), "utf-8")
    print(f"{out}: {SLUG}.py {len(code) // 1024} КБ, модель {args.model}, веса {digest or 'без сверки'}")


if __name__ == "__main__":
    main()
