.PHONY: install-docker up down logs restart build-backend build-frontend shell-backend verify

install-docker:
	@echo "Installing Docker Engine on Ubuntu 24.04..."
	curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
	echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu noble stable" \
	  | sudo tee /etc/apt/sources.list.d/docker.list
	sudo apt-get update
	sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
	sudo usermod -aG docker $(shell whoami)
	sudo tee /etc/docker/daemon.json <<'EOF'\n{\n  "registry-mirrors": ["https://mirror.ccs.tencentyun.com"],\n  "insecure-registries": ["localhost:5000"],\n  "log-driver": "json-file",\n  "log-opts": {"max-size": "10m", "max-file": "3"}\n}\nEOF
	sudo systemctl restart docker
	@echo "Docker installed. Run: newgrp docker"

up:
	docker compose up -d

down:
	docker compose down

logs:
	docker compose logs -f

restart:
	docker compose restart

build-backend:
	docker compose build backend celery-worker celery-beat

build-frontend:
	docker compose build frontend

shell-backend:
	docker compose exec backend bash

verify:
	@echo "=== Service Health ==="
	@curl -sf http://localhost/api/health && echo " ✓ Backend OK" || echo " ✗ Backend not ready"
	@curl -sf http://localhost:5000/v2/ && echo " ✓ Registry OK" || echo " ✗ Registry not ready"
	@curl -sf http://localhost/ | grep -q html && echo " ✓ Frontend OK" || echo " ✗ Frontend not ready"
	@echo "=== Done ==="
