# FactoryFlow WMS — 本地与 CI 共用的验证入口
#
# 所有目标都从仓库根目录或 backend/ 目录运行均可，不依赖开发者主机绝对路径。
# 凭据通过环境变量注入，不写入仓库：
#   FFWMS_DATABASE_URL / FFWMS_TEST_DATABASE_URL

BACKEND ?= backend
PYTHON ?= backend/.venv/bin/python
PIP    ?= backend/.venv/bin/pip
PYTEST ?= backend/.venv/bin/pytest
ALEMBIC?= backend/.venv/bin/alembic

.DEFAULT_GOAL := help
.PHONY: help venv install migrate seed acceptance evidence test contract docs-check capabilities invariants reconcile shadow-check check lint ci clean web-install web-build web-check web-e2e

help:
	@echo "make venv      创建 backend 虚拟环境"
	@echo "make install   安装 backend（可编辑 + dev 依赖）"
	@echo "make migrate   迁移开发数据库（需 FFWMS_DATABASE_URL）"
	@echo "make seed      写入标准主数据种子（幂等，不覆盖既有数据）"
	@echo "make test      运行测试（需 FFWMS_TEST_DATABASE_URL）"
	@echo "make contract  RCS mock 合同测试（RC-01~RC-12，无需数据库）"
	@echo "make docs-check 领域设计文档跨文档一致性检查（无需依赖）"
	@echo "make capabilities 校验 AI-Ready 能力契约与帮助文档，导出 manifest"
	@echo "make invariants  校验库存不变量（只读）"
	@echo "make check     迁移校验 + 测试（CI 使用同一套命令）"
	@echo "make ci        lint + contract + check"
	@echo "make clean     清理 Python 生成物与本地虚拟环境"

venv:
	python3.12 -m venv backend/.venv
	python3.12 -m venv tools/rcs-mock/.venv

install: venv
	$(PIP) install --upgrade pip
	$(PIP) install -e "backend[dev]"
	tools/rcs-mock/.venv/bin/pip install --upgrade pip
	tools/rcs-mock/.venv/bin/pip install -e "tools/rcs-mock[dev]"

migrate:
	cd backend && ../$(ALEMBIC) upgrade head

test:
	cd backend && ../$(PYTEST)

contract:
	PYTHONPATH=tools/rcs-mock tools/rcs-mock/.venv/bin/pytest tests/contract

docs-check:
	$(PYTHON) tools/docs-check/xdoc_consistency.py

capabilities:
	$(PYTHON) tools/wms-ops/validate_capabilities.py
	$(PYTHON) tools/wms-ops/permission_matrix.py --check

invariants:
	cd backend && ../$(PYTHON) ../tools/wms-ops/verify_invariants.py

seed:
	cd $(BACKEND) && ../$(PYTHON) ../tools/wms-ops/seed_standard.py

acceptance:
	@echo "用法: backend/.venv/bin/python tools/wms-ops/acceptance_report.py [warehouse_id]"

evidence:
	@echo "用法: backend/.venv/bin/python tools/wms-ops/inbound_evidence.py <receipt_id>"

reconcile:
	cd backend && ../$(PYTHON) ../tools/wms-ops/reconcile.py

shadow-check:
	cd backend && ../$(PYTHON) ../tools/wms-ops/shadow_compare.py

lint:
	$(PYTHON) -m compileall -q backend/src backend/tests
	tools/rcs-mock/.venv/bin/python -m compileall -q tools/rcs-mock/rcs_mock tests/contract

check: test

ci: lint docs-check capabilities contract check

# ---------------------------------------------------------------- web (P0006.1)
web-install:
	cd web && npm ci

web-build:
	cd web && npm run build

web-check:
	cd web && npx tsc -b --noEmit
	cd web && npx eslint .
	cd web && npx vitest run

web-e2e:
	# Each suite documents its own precondition (a fresh database), so they run in sequence
	# with a clean database each time rather than sharing accumulated state.
	bash web/e2e/prepare-db.sh
	cd web && npx playwright test e2e/web-console.spec.ts
	bash web/e2e/prepare-db.sh
	cd web && FFWMS_EVIDENCE=p0006.2 npx playwright test e2e/designer.spec.ts
	bash web/e2e/prepare-db.sh
	cd web && FFWMS_EVIDENCE=p0006.3 npx playwright test e2e/console.spec.ts

clean:
	find backend -name '__pycache__' -type d -prune -exec rm -rf {} +
	rm -rf backend/.pytest_cache backend/src/factoryflow.egg-info
	find tools/rcs-mock -name '__pycache__' -type d -prune -exec rm -rf {} +
	rm -rf tools/rcs-mock/.pytest_cache tools/rcs-mock/rcs_mock.egg-info .pytest_cache tests/contract/__pycache__
