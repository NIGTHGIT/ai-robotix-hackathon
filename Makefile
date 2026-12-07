PYTHON ?= python3
COLLECTION ?= ./collection
OUT ?= ./outputs
DRY_RUN ?=

.PHONY: run bench web
run:
	PYTHONPATH=src $(PYTHON) src/main.py --collection "$(COLLECTION)" --out "$(OUT)" $(DRY_RUN)

bench:
	PYTHONPATH=src $(PYTHON) src/main.py --collection "$(COLLECTION)" --out "$(OUT)" --bench $(DRY_RUN)

web:
	PYTHONPATH=src $(PYTHON) src/web.py --out "$(OUT)" --port 8765
