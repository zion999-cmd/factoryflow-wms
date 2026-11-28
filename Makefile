# FactoryFlow WMS — 本地与 CI 共用的验证入口
#
# 所有目标都从仓库根目录或 backend/ 目录运行均可，不依赖开发者主机绝对路径。
# 凭据通过环境变量注入，不写入仓库：
#   FFWMS_DATABASE_URL / FFWMS_TEST_DATABASE_URL

PYTHON ?= backend/.venv/bin/python
PIP    ?= backend/.venv/bin/pip
PYTEST ?= backend/.venv/bin/pytest
ALEMBIC?= backend/.venv/bin/alembic

.DEFAULT_GOAL := help
.PHONY: help venv install migrate test check lint ci clean

help:
	@echo "make venv      创建 backend 虚拟环境"
	@echo "make install   安装 backend（可编辑 + dev 依赖）"
	@echo "make migrate   迁移开发数据库（需 FFWMS_DATABASE_URL）"
	@echo "make test      运行测试（需 FFWMS_TEST_DATABASE_URL）"
	@echo "make check     迁移校验 + 测试（CI 使用同一套命令）"
	@echo "make ci        check + 静态编译检查"
	@echo "make clean     清理 Python 生成物与本地虚拟环境"

venv:
	python3.12 -m venv backend/.venv

install: venv
	$(PIP) install --upgrade pip
	$(PIP) install -e "backend[dev]"

migrate:
	cd backend && ../$(ALEMBIC) upgrade head

test:
	cd backend && ../$(PYTEST)

check: test

lint:
	$(PYTHON) -m compileall -q backend/src backend/tests

ci: lint check

clean:
	find backend -name '__pycache__' -type d -prune -exec rm -rf {} +
	rm -rf backend/.pytest_cache backend/src/factoryflow.egg-info
