PYTHON ?= python3
COLLECTION ?= ./collection
OUT ?= ./outputs
DRY_RUN ?=

.PHONY: run
run:
	PYTHONPATH=src $(PYTHON) src/main.py --collection "$(COLLECTION)" --out "$(OUT)" $(DRY_RUN)
