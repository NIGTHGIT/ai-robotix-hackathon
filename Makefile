PYTHON ?= python3
COLLECTION ?= ./collection
OUT ?= ./outputs
DRY_RUN ?=
REPEATS ?= 3

.PHONY: run bench benchmark web
run:
	PYTHONPATH=src $(PYTHON) src/main.py --collection "$(COLLECTION)" --out "$(OUT)" $(DRY_RUN)

bench:
	PYTHONPATH=src $(PYTHON) src/main.py --collection "$(COLLECTION)" --out "$(OUT)" --bench $(DRY_RUN)

benchmark:
	PYTHONPATH=src $(PYTHON) src/benchmark.py --collection "$(COLLECTION)" --out "$(OUT)/.benchmarks" --repeats $(REPEATS) $(DRY_RUN)

web:
	PYTHONPATH=src $(PYTHON) src/web.py --out "$(OUT)" --port 8765
