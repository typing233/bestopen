import random
import time
from pathlib import Path

import docker
import docker.errors
import httpx

from app.skills.base import BaseSkill
from app.config import settings


class BuildError(Exception):
    pass


class BuildAndVerifySkill(BaseSkill):
    def run(self, context: dict) -> dict:
        self.publish_step("build_and_verify")
        repo_path = context["repo_path"]
        tool_id = context["tool_id"]
        name = context.get("name", "tool")
        port = int(context.get("container_port", context.get("suggested_port", 8080)))

        # Sanitize image name
        image_name = f"tool-{name[:40].lower().replace(' ', '-').replace('_', '-')}"
        image_name = "".join(c for c in image_name if c.isalnum() or c == "-")
        image_tag = tool_id[:8]
        full_image = f"{settings.REGISTRY_URL}/{image_name}:{image_tag}"

        client = docker.from_env()

        # Build
        self.log(f"Building image {full_image} ...")
        log_lines = []
        try:
            for chunk in client.api.build(
                path=repo_path,
                tag=full_image,
                rm=True,
                decode=True,
                buildargs={},
                timeout=600,
            ):
                if "stream" in chunk:
                    line = chunk["stream"].rstrip()
                    if line:
                        self.log(line)
                        log_lines.append(line)
                elif "error" in chunk:
                    error_detail = chunk.get("errorDetail", {}).get("message", chunk["error"])
                    raise BuildError(f"Docker build error: {error_detail}\n\nFull log:\n" + "\n".join(log_lines[-50:]))
        except docker.errors.BuildError as e:
            raise BuildError(f"Docker build failed: {e}")

        self.log(f"Build successful. Pushing to registry...")

        # Push
        try:
            for line in client.images.push(full_image, stream=True, decode=True):
                if "status" in line:
                    self.log(f"push: {line['status']}")
                elif "error" in line:
                    raise BuildError(f"Push failed: {line['error']}")
        except Exception as e:
            raise BuildError(f"Push to registry failed: {e}")

        self.log("Image pushed. Starting verification container...")

        # Verify with test container on a random host port
        test_port = random.randint(39000, 39999)
        test_container = None
        try:
            test_container = client.containers.run(
                image=full_image,
                detach=True,
                remove=False,
                ports={f"{port}/tcp": test_port},
                mem_limit="1536m",
                nano_cpus=1_000_000_000,
                pids_limit=200,
                tmpfs={"/tmp": "rw,nosuid,size=256m"},
                user="1000:1000",
                security_opt=["no-new-privileges:true"],
                cap_drop=["ALL"],
                sysctls={"net.ipv6.conf.all.disable_ipv6": "1"},
            )

            # Poll health endpoint — from inside the Celery container, reach the host port via host.docker.internal
            verify_host = "host.docker.internal"
            verified = False
            deadline = time.time() + 90
            while time.time() < deadline:
                try:
                    resp = httpx.get(f"http://{verify_host}:{test_port}/", timeout=3)
                    if resp.status_code < 500:
                        verified = True
                        break
                except Exception:
                    pass
                time.sleep(2)

            if not verified:
                logs = test_container.logs(tail=30).decode(errors="ignore")
                raise BuildError(f"Service did not become healthy within 60s.\nContainer logs:\n{logs}")

            self.log(f"Service verified at port {test_port}. Build complete!")

        finally:
            if test_container:
                try:
                    test_container.stop(timeout=5)
                    test_container.remove(force=True)
                except Exception:
                    pass

        return {"image_name": image_name, "image_tag": image_tag}
