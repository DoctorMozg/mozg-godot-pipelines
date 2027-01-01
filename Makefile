.PHONY: help fmt lint types test test-godot test-browser test-codex validate hooks static check
.PHONY: eval-offline eval-fast eval-full

SUITES := tests $(patsubst %/,%,$(wildcard plugins/*/tests/))
PLUGINS := $(patsubst %/,%,$(wildcard plugins/*/))
TEST_WORKERS ?= 4

help:
	@echo "Targets:"
	@echo "  fmt        Format and auto-fix Python"
	@echo "  lint       ruff check, ruff format --check and the skill lint"
	@echo "  types      mypy --strict on tools, tests and plugin sources"
	@echo "  test       pytest per suite, side by side (live_* tests excluded)"
	@echo "  test-godot pytest of the live_godot tests, which run a real Godot binary"
	@echo "  test-browser pytest of the live_browser tests, which drive headless Chrome"
	@echo "  test-codex pytest of the live_codex test, which drives the codex CLI"
	@echo "  validate   claude plugin validate --strict everywhere, bin/ warning accepted"
	@echo "  hooks      pre-commit on tracked and new (untracked, not ignored) files"
	@echo "  static     lint + types + validate + hooks, in parallel"
	@echo "  check      static, then test"
	@echo "  eval-offline   Check debug examples and skill routing without a Claude session"
	@echo "  eval-fast      Milestone evaluations on initialized games (billed, Opus 4.6)"
	@echo "  eval-full      Release evaluations on initialized games (billed, Opus 5.6)"

eval-offline:
	pytest -q tests/test_eval_commands.py plugins/godot-core/tests/test_debug_setup.py::TestRequired \
	  plugins/godot-core/tests/test_hooks.py::test_session_start_routes_debug_and_optimize_without_a_project \
	  plugins/godot-core/tests/test_debug_guidance.py plugins/godot-core/tests/test_engine_scan.py

eval-fast eval-full:
	python3 tools/eval_run.py $(patsubst eval-%,%,$@)

fmt:
	ruff format .
	ruff check --fix .

lint:
	ruff check .
	ruff format --check .
	python3 tools/lint_skills.py
	python3 tools/repo_rules.py

# Each plugin is checked on its own: test and script module names repeat across plugins.
types: types/tools $(PLUGINS:%=types/%)

# Repo tests that compare two kits import both; plugins themselves never do.
types/tools:
	MYPYPATH=plugins/godot-assets/src:plugins/godot-l10n/src:plugins/godot-core/src:plugins/godot-audio/src \
	  mypy --cache-dir .mypy_cache/tools tools tests

types/plugins/%:
	@plugin=plugins/$*; [ -d "$$plugin/src" ] || exit 0; extra=; \
	for dir in scripts hooks; do \
	  find "$$plugin/$$dir" -maxdepth 1 -name '*.py' 2>/dev/null | grep -q . && extra="$$extra $$plugin/$$dir"; \
	done; \
	MYPYPATH="$$plugin/src:$$plugin/tests" mypy --cache-dir .mypy_cache/$* "$$plugin/src" "$$plugin/tests" $$extra

# One process per suite: each has its own conftest, and `from conftest import` takes the first one loaded.
test:
	$(MAKE) -j -O $(SUITES:%=test/%)

test/%:
	@[ -n "$$(find $* -name 'test_*.py' -print -quit)" ] || exit 0; \
	pytest -q -n $(TEST_WORKERS) -o cache_dir=.pytest_cache/$(subst /,_,$*) $*

test-godot: MARK = live_godot
test-browser: MARK = live_browser
test-codex: MARK = live_codex
test-godot test-browser test-codex:
	@for suite in $(SUITES); do \
	  [ -n "$$(find $$suite -name 'test_*.py' -print -quit)" ] || continue; \
	  pytest -q -m $(MARK) -o cache_dir=.pytest_cache/$(MARK)_$$(echo $$suite | tr / _) $$suite; \
	  status=$$?; [ $$status -eq 0 ] || [ $$status -eq 5 ] || exit 1; \
	done

validate: validate/. $(PLUGINS:%=validate/%)

validate/%:
	python3 tools/validate_plugin.py $*

# --all-files sees tracked files only; new files would skip the hooks until committed.
hooks:
	git ls-files -z --cached --others --exclude-standard | xargs -0 pre-commit run --files

static:
	$(MAKE) -j -O lint types validate hooks

check: static test
	@echo ""
	@echo "All checks passed."
