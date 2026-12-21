PYTHON ?= python3
TESTS ?= tests

.PHONY: test
test:
	$(PYTHON) -m pytest -q $(TESTS)
