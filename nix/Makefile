.PHONY: help build shell template check deploy deploy-host clean clean-all

DC := docker compose --env-file ../.env
# The upstream image keeps the Nix executable in /nix. Reusing a store
# from an older image would hide the new binary, even after a rebuild.
export NIX_IMAGE_VERSION := $(shell sed -n 's|^FROM nixos/nix:||p' Dockerfile)
VMA_FILE := vzdump-qemu-nixos-template.vma.zst
TEMPLATE_VMID := 9001
PVE_HOST := pve1
PVE_DUMP_DIR := /var/lib/vz/dump
SSH_KEY := ../ansible/keys/deploy
SSH_USER := deploy
SSH_OPTS := -i $(SSH_KEY) -o StrictHostKeyChecking=accept-new

# Use KVM-accelerated service if /dev/kvm exists, otherwise fall back to TCG
NIX_SVC := $(if $(wildcard /dev/kvm),nix-kvm,nix)

help:
	@echo "homelab-nix - NixOS image builder"
	@echo ""
	@echo "Available targets:"
	@echo "  build     - Build the Nix builder Docker image"
	@echo "  shell     - Open interactive shell in Nix container"
	@echo "  template  - Build the NixOS Proxmox VMA template image"
	@echo "  check [HOSTS=\"dns1 bao\"] - Build every host toplevel without deploying (the CI gate)"
	@echo "  deploy    - Upload VMA to Proxmox, restore as VM, convert to template"
	@echo "  deploy-host HOST=<name> [TARGET=<ip>] [NOCONFIRM=1] - Build, diff, dry-activate, confirm, switch"
	@echo "  clean     - Remove Docker resources and build output (keeps Nix store cache)"
	@echo "  clean-all - Remove everything including Nix store cache volume"

build:
	$(DC) build

shell:
	$(DC) run --rm --entrypoint bash nix

template:
	@mkdir -p output
	$(DC) run --rm --entrypoint bash $(NIX_SVC) /workspace/nix/build.sh

deploy: output/$(VMA_FILE)
	scp $(SSH_OPTS) output/$(VMA_FILE) $(SSH_USER)@$(PVE_HOST):/tmp/$(VMA_FILE)
	ssh $(SSH_OPTS) $(SSH_USER)@$(PVE_HOST) sudo mv /tmp/$(VMA_FILE) $(PVE_DUMP_DIR)/
	ssh $(SSH_OPTS) $(SSH_USER)@$(PVE_HOST) sudo qmrestore $(PVE_DUMP_DIR)/$(VMA_FILE) $(TEMPLATE_VMID) --unique true
	ssh $(SSH_OPTS) $(SSH_USER)@$(PVE_HOST) sudo qm template $(TEMPLATE_VMID)
	@echo ""
	@echo "Template $(TEMPLATE_VMID) created on $(PVE_HOST)"

check:
	$(DC) run --rm --build --entrypoint bash -e HOSTS="$(HOSTS)" -e NIX_IMAGE_VERSION $(NIX_SVC) /workspace/nix/check.sh

deploy-host:
	@[ -n "$(HOST)" ] || (echo "ERROR: HOST required (e.g., HOST=nixos-test)" && exit 1)
	@[ -f "$(SSH_KEY)" ] || (echo "ERROR: Deploy key not found at $(SSH_KEY)" && exit 1)
	$(DC) run --rm --entrypoint bash \
		-v $(abspath $(SSH_KEY)):/root/.ssh/deploy:ro \
		-e DEPLOY_TARGET=$(or $(TARGET),$(HOST)) \
		-e CONFIRM=$(if $(NOCONFIRM),no,yes) \
		$(NIX_SVC) /workspace/nix/deploy.sh $(HOST)

output/$(VMA_FILE):
	@echo "No VMA image found. Run 'make template' first."
	@exit 1

clean:
	$(DC) down
	docker rmi homelab-nix:$(NIX_IMAGE_VERSION) 2>/dev/null || true
	rm -rf output/

clean-all:
	$(DC) down -v
	docker rmi homelab-nix:$(NIX_IMAGE_VERSION) 2>/dev/null || true
	rm -rf output/
