.PHONY: help install test lint fmt local-init local-once local-plan local-run up down logs \
        demo-add demo-remove demo-stop demo-drift demo-report status

PY ?= python3
SIM = docker compose exec dynobs dynobs sim --inventory /data/inventory.json

help:  ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'

install:  ## dev install
	pip install -e ".[dev]"

test:  ## run tests
	$(PY) -m pytest -q

lint:  ## ruff lint + format check
	ruff check . && ruff format --check .

fmt:  ## auto-format
	ruff format . && ruff check --fix .

# --- no Docker, no Proxmox ------------------------------------------------------------
local-init:  ## create a local fake inventory in .local/
	mkdir -p .local/targets && cp deploy/demo/inventory.json .local/inventory.json

local-plan:  ## show what would change (dry run)
	PYTHONPATH=src $(PY) -m dynobs.cli once -c config/dynobs.local.toml --dry-run

local-once:  ## run one reconcile cycle
	PYTHONPATH=src $(PY) -m dynobs.cli once -c config/dynobs.local.toml

local-run:  ## run the daemon (http://127.0.0.1:9876/metrics)
	PYTHONPATH=src $(PY) -m dynobs.cli run -c config/dynobs.local.toml

# --- full stack: dynobs + Prometheus + Grafana + 3 node-exporters ---------------------------
up:  ## build and start the demo stack
	docker compose up -d --build
	@echo "Grafana http://localhost:3000 (admin/admin) | Prometheus http://localhost:9090/targets | dynobs http://localhost:9876/status"

down:  ## stop the stack and delete its volumes
	docker compose down -v

logs:  ## follow dynobs logs
	docker compose logs -f dynobs

demo-add:  ## "create a VM": appears in Prometheus within one interval, no manual config
	$(SIM) add --name app-$$(date +%s) --address node3 --tags app

demo-remove:  ## "delete a VM" (NAME=web-1)
	$(SIM) remove --name $(NAME)

demo-stop:  ## "stop a VM" (NAME=web-1); start again with: $(SIM) start --name web-1
	$(SIM) stop --name $(NAME)

demo-drift:  ## sabotage the live config; dynobs repairs it on the next cycle
	docker compose exec dynobs python -c "open('/targets/dynobs.json','w').write('[]')"

demo-report:  ## latency statistics from the event log
	docker compose exec dynobs dynobs report --events /data/events.jsonl

status:  ## last cycle as JSON
	@curl -s localhost:9876/status | $(PY) -m json.tool
