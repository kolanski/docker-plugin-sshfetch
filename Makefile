# sshfetch Docker Volume Plugin
# ================================

PLUGIN_NAME ?= sshfetch
PLUGIN_TAG ?= $(PLUGIN_NAME):latest

# Для публикации на Docker Hub / GHCR
REGISTRY ?= ghcr.io
REPO ?= $(shell git config --get remote.origin.url | sed 's/.*github.com[:/]\(.*\)\.git/\1/' | tr '[:upper:]' '[:lower:]')
FULL_TAG = $(REGISTRY)/$(REPO):latest

.PHONY: all build install uninstall enable disable push clean test help

all: build install ## Build and install plugin

# ================================
# BUILD
# ================================

build: ## Build the plugin
	@echo "=== Building $(PLUGIN_NAME) plugin ==="
	@mkdir -p plugin-build/rootfs

	@# Build Docker image
	docker build -t $(PLUGIN_NAME)-rootfs -f Dockerfile .

	@# Export rootfs
	@rm -rf plugin-build/rootfs
	@mkdir -p plugin-build/rootfs
	@CONTAINER_ID=$$(docker create $(PLUGIN_NAME)-rootfs true) && \
		docker export $$CONTAINER_ID | tar -x -C plugin-build/rootfs && \
		docker rm $$CONTAINER_ID > /dev/null

	@# Copy config
	@cp config.json plugin-build/

	@echo "=== Build complete ==="

# ================================
# INSTALL / UNINSTALL
# ================================

install: build ## Install plugin locally
	@echo "=== Installing plugin ==="
	-@docker plugin disable $(PLUGIN_TAG) 2>/dev/null || true
	-@docker plugin rm $(PLUGIN_TAG) 2>/dev/null || true
	docker plugin create $(PLUGIN_TAG) plugin-build/
	docker plugin enable $(PLUGIN_TAG)
	@echo "=== Plugin installed: $(PLUGIN_TAG) ==="

uninstall: ## Uninstall plugin
	-docker plugin disable $(PLUGIN_TAG) 2>/dev/null || true
	-docker plugin rm $(PLUGIN_TAG) 2>/dev/null || true
	@echo "=== Plugin uninstalled ==="

enable: ## Enable plugin
	docker plugin enable $(PLUGIN_TAG)

disable: ## Disable plugin
	docker plugin disable $(PLUGIN_TAG)

# ================================
# PUBLISH
# ================================

push: build ## Push plugin to registry (GHCR/Docker Hub)
	@echo "=== Pushing to $(FULL_TAG) ==="
	-@docker plugin disable $(FULL_TAG) 2>/dev/null || true
	-@docker plugin rm $(FULL_TAG) 2>/dev/null || true
	docker plugin create $(FULL_TAG) plugin-build/
	docker plugin push $(FULL_TAG)
	@echo "=== Pushed: $(FULL_TAG) ==="
	@echo ""
	@echo "Users can now install with:"
	@echo "  docker plugin install $(FULL_TAG)"

# ================================
# TEST
# ================================

test: install ## Run tests
	@echo "=== Running tests ==="
	docker-compose -f docker-compose.test.yml down -v 2>/dev/null || true
	docker-compose -f docker-compose.test.yml up --abort-on-container-exit
	@echo "=== Tests passed ==="

# ================================
# CLEAN
# ================================

clean: ## Clean build artifacts
	rm -rf plugin-build/rootfs
	rm -rf __pycache__
	-docker plugin disable $(PLUGIN_TAG) 2>/dev/null || true
	-docker plugin rm $(PLUGIN_TAG) 2>/dev/null || true
	-docker rmi $(PLUGIN_NAME)-rootfs 2>/dev/null || true
	@echo "=== Cleaned ==="

# ================================
# HELP
# ================================

help: ## Show this help
	@echo "sshfetch - Docker Volume Plugin"
	@echo ""
	@echo "Usage: make [target]"
	@echo ""
	@echo "Targets:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'
	@echo ""
	@echo "Examples:"
	@echo "  make install          # Build and install locally"
	@echo "  make test             # Run integration tests"
	@echo "  make push             # Push to GitHub Container Registry"
