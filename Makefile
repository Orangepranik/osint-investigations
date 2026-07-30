SHELL := /bin/sh
PY    ?= python3

.DEFAULT_GOAL := help

.PHONY: help new validate index check manifest deps redlines

help: ## Показать список команд
	@echo "Команды:"
	@grep -hE '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN{FS=":.*?## "}{printf "  make %-22s %s\n", $$1, $$2}'
	@echo
	@echo "Примеры:"
	@echo "  make new TITLE=\"Отравление собак в микрорайоне Западный\""
	@echo "  make manifest CASE=cases/2026/2026-001-otravlenie-sobak"
	@echo "  make check"

deps: ## Установить зависимости скриптов
	$(PY) -m pip install -r scripts/requirements.txt

new: ## Создать каркас дела: make new TITLE="..."
ifndef TITLE
	$(error Укажите название: make new TITLE="Краткое название дела")
endif
	@$(PY) scripts/new_case.py "$(TITLE)"

validate: ## Проверить карточки дел, состав файлов и «красные линии»
	@$(PY) scripts/validate_cases.py

index: ## Пересобрать индекс дел в README.md и cases/README.md
	@$(PY) scripts/build_index.py

check: ## Полная проверка: валидация + актуальность индекса (как в CI)
	@$(PY) scripts/validate_cases.py
	@$(PY) scripts/build_index.py --check

manifest: ## Пересчитать SHA-256: make manifest CASE=cases/2026/2026-001-slug
ifndef CASE
	$(error Укажите дело: make manifest CASE=cases/2026/2026-001-slug)
endif
	@cd "$(CASE)" && tmp=`mktemp` && \
	  find evidence -type f \
	    ! -name 'MANIFEST.sha256' ! -name 'README.md' ! -name 'evidence-log.csv' \
	    -exec sha256sum {} \; | sort -k2 > "$$tmp" && \
	  { echo "# SHA-256 доказательств дела. Пересчёт: make manifest CASE=$(CASE)"; \
	    cat "$$tmp"; } > evidence/MANIFEST.sha256 && rm -f "$$tmp"
	@echo "Манифест обновлён: $(CASE)/evidence/MANIFEST.sha256"

redlines: ## Проверить рабочее дерево на признаки персональных данных
	@$(PY) scripts/validate_cases.py | grep -E 'Красные линии|телефон|квартир|паспорт|СНИЛС|адрес' \
	  || echo "Явных признаков персональных данных не найдено (это не замена чтению диффа)."
