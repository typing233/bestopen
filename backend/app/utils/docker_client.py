import threading
import logging
import time

import docker

_lock = threading.Lock()
_client: docker.DockerClient | None = None
_logger = logging.getLogger(__name__)
_last_ping: float = 0
_PING_INTERVAL = 30
_consecutive_failures: int = 0
_MAX_FAILURES_BEFORE_RECREATE = 3


def get_docker_client() -> docker.DockerClient:
    global _client, _last_ping, _consecutive_failures
    now = time.monotonic()
    if _client is None:
        with _lock:
            if _client is None:
                _client = _create_client()
                _last_ping = now
                _consecutive_failures = 0
                return _client
    if now - _last_ping < _PING_INTERVAL:
        return _client
    try:
        _client.ping()
        _last_ping = now
        _consecutive_failures = 0
    except Exception:
        _consecutive_failures += 1
        _logger.warning(
            f"Docker client ping failed (failure #{_consecutive_failures}), reconnecting..."
        )
        with _lock:
            try:
                _client.close()
            except Exception:
                pass
            _client = _create_client()
            _last_ping = time.monotonic()
            _consecutive_failures = 0
    return _client


def _create_client() -> docker.DockerClient:
    return docker.DockerClient(
        base_url="unix:///var/run/docker.sock",
        timeout=180,
        max_pool_size=80,
    )


def safe_docker_op(op, *args, retries: int = 2, **kwargs):
    """Execute a Docker operation with automatic retry on transient failures."""
    last_err = None
    for attempt in range(retries + 1):
        try:
            return op(*args, **kwargs)
        except docker.errors.APIError as e:
            last_err = e
            err_str = str(e).lower()
            if "connection" in err_str or "timeout" in err_str or "broken pipe" in err_str:
                _logger.warning(f"Docker transient error (attempt {attempt + 1}): {e}")
                if attempt < retries:
                    time.sleep(0.3 * (attempt + 1))
                    get_docker_client()  # force reconnect
                    continue
            raise
        except (ConnectionError, OSError) as e:
            last_err = e
            _logger.warning(f"Docker connection error (attempt {attempt + 1}): {e}")
            if attempt < retries:
                time.sleep(0.3 * (attempt + 1))
                get_docker_client()
                continue
            raise
    raise last_err
