PY ?= python

.PHONY: install lint test claims rules-doc cedar check demo showcase eval evidence hooks serve doctor clean deck demo-cards analytics video submission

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
	cd submission/deck && npm ci && node build_deck.js ../../evidence.json ../slides/Mandat_VTB.pptx
	$(PY) submission/deck/finish_deck.py submission/slides/Mandat_VTB.pptx
	soffice --headless --convert-to pdf --outdir submission/slides submission/slides/Mandat_VTB.pptx
	$(PY) submission/deck/finish_deck.py --pdf submission/slides/Mandat_VTB.pdf
	$(PY) submission/deck/qa_deck.py submission/slides/Mandat_VTB.pdf
	$(PY) submission/deck/export_slides.py submission/slides/Mandat_VTB.pptx submission/slides/Mandat_VTB.pdf

analytics:
	$(PY) submission/analytics/build_model.py
	$(PY) submission/analytics/sensitivity.py
	$(PY) submission/analytics/build_docs.py

video:
	$(PY) submission/video/capture.py
	node submission/video/build_video.js

# Полная сдача: модель → колода → видео → документы и папка для облачного диска в var/submission.
submission:
	$(PY) submission/analytics/build_model.py
	$(PY) submission/analytics/sensitivity.py
	$(MAKE) deck video
	$(PY) submission/analytics/build_docs.py --package var/submission

clean:
	rm -rf var build dist .pytest_cache .ruff_cache src/*.egg-info
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
