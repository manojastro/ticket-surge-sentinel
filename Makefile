PY ?= python

setup test demo run verify-audit replay submission:
	$(PY) scripts/tasks.py $@

.PHONY: setup test demo run verify-audit replay submission
