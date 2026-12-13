PY ?= python

.PHONY: install lint test claims rules-doc cedar check demo showcase eval evidence hooks serve doctor clean deck deck-tochka demo-cards analytics video submission

install:
	$(PY) -m pip install --require-hashes -r requirements/pip.lock
	$(PY) -m pip install --require-hashes -r requirements/dev.lock -r requirements/build.lock
	$(PY) -m pip install --no-deps --no-build-isolation -e .

lint:
	$(PY) -m ruff check src tests scripts tools
	$(PY) -m ruff format --check src tests scripts tools
	$(PY) -m mypy

test:
	$(PY) -m pytest

claims:
	$(PY) scripts/lint_claims.py
	$(PY) scripts/sync_evidence_marks.py --check
	$(PY) scripts/check_links.py

rules-doc:
	$(PY) scripts/gen_rules_doc.py
	$(PY) scripts/gen_norm_cards.py

cedar:
	$(PY) scripts/export_cedar.py

check: lint test claims

demo:
	mandat demo

showcase:
	mandat showcase

eval:
	mandat eval --per-defect 6

evidence:
	$(PY) scripts/build_evidence.py

# Хук перед push: evidence.json и числа в текстах сверяются до того, как красным станет CI.
hooks:
	git config core.hooksPath scripts/hooks

serve:
	mandat serve

doctor:
	$(PY) scripts/doctor.py

demo-cards: demo
	$(PY) scripts/export_demo_cards.py

deck:
	mandat showcase --out var/showcase > /dev/null
	$(PY) scripts/build_site.py --scrub var/scrub.json > /dev/null
	cd submission/deck && npm ci && node build_deck.js ../../evidence.json ../slides/Mandat.pptx
	$(PY) submission/deck/finish_deck.py submission/slides/Mandat.pptx
	soffice --headless --convert-to pdf --outdir submission/slides submission/slides/Mandat.pptx
	$(PY) submission/deck/finish_deck.py --pdf submission/slides/Mandat.pdf
	$(PY) submission/deck/qa_deck.py submission/slides/Mandat.pdf
	$(PY) submission/deck/export_slides.py submission/slides/Mandat.pptx submission/slides/Mandat.pdf

# Колода для заявки в программу Точки для стартапов: те же макеты и числа, слайды — submission/deck/tochka_slides.js.
# Картинки слайдов — в site/slides/tochka для страницы tochka.html, текст выступления — submission/tochka/SPEAKER_NOTES.md.
deck-tochka:
	mandat showcase --out var/showcase > /dev/null
	$(PY) scripts/build_site.py --scrub var/scrub.json > /dev/null
	cd submission/deck && npm ci && DECK_PROFILE=tochka node build_deck.js ../../evidence.json ../slides/Mandat_Tochka.pptx
	$(PY) submission/deck/finish_deck.py submission/slides/Mandat_Tochka.pptx
	soffice --headless --convert-to pdf --outdir submission/slides submission/slides/Mandat_Tochka.pptx
	$(PY) submission/deck/finish_deck.py --pdf submission/slides/Mandat_Tochka.pdf
	$(PY) submission/deck/qa_deck.py submission/slides/Mandat_Tochka.pdf
	$(PY) submission/deck/export_slides.py --out site/slides/tochka --notes submission/tochka/SPEAKER_NOTES.md \
		--source submission/deck/tochka_slides.js submission/slides/Mandat_Tochka.pptx submission/slides/Mandat_Tochka.pdf

analytics:
	$(PY) submission/analytics/build_model.py
	$(PY) submission/analytics/sensitivity.py
	$(PY) submission/analytics/build_docs.py

video:
	$(PY) submission/video/capture.py
	node submission/video/build_video.js

# Полная сборка: модель → колода → видео → документы и папка для облачного диска в var/submission.
submission:
	$(PY) submission/analytics/build_model.py
	$(PY) submission/analytics/sensitivity.py
	$(MAKE) deck video
	$(PY) submission/analytics/build_docs.py --package var/submission

clean:
	rm -rf var build dist .pytest_cache .ruff_cache src/*.egg-info
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
